"""
The built-in soil types hold field capacity and wilting point as shares of the soil volume, and a chosen
soil type sets the analysis's wilting point and stress level; field capacity stays the one measured from
the readings when they allow it. Without a soil type the thresholds are estimated from the readings as
before.
"""
import importlib.util
import pathlib
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from core import settings
from core.config import SOIL_WILTING_POINTS
from schemas import Dataset as DatasetScheme
from utils.soil_analysis import (
    calculate_field_capacity,
    calculate_irrigation_datapoints,
    calculate_soil_analysis_metrics,
    preprocess_dataset,
    root_zone_thresholds,
)

DEPTHS = (10, 20, 30, 40, 50, 60)


def reading(when, moisture, rain=0.0):
    values = {f"soil_moisture_{d}": moisture for d in DEPTHS}
    return DatasetScheme(dataset_id="field-1", date=when, rain=rain, temperature=20.0, humidity=60.0, **values)


def days_of_readings(moistures, rain_on_first_day=0.0):
    """One reading every 6 hours, a day per moisture (%); optional rain in the first reading."""
    start = datetime(2024, 6, 1)
    data = []
    for day, moisture in enumerate(moistures):
        for hour in (0, 6, 12, 18):
            rain = rain_on_first_day if (day, hour) == (0, 0) else 0.0
            data.append(reading(start + timedelta(days=day, hours=hour), moisture, rain))
    return data


# Wet after 12 mm of rain, then drying out: the peak after the rain is a measurable field capacity of 30 %.
DRYING = days_of_readings([30, 28, 25, 22, 19, 16, 13, 11, 10, 9], rain_on_first_day=12.0)
# The same drying without rain: no field capacity can be measured.
DRYING_WITHOUT_RAIN = days_of_readings([30, 28, 25, 22, 19, 16, 13, 11, 10, 9])


# --- the built-in table -----------------------------------------------------------------------------

# Rawls, Brakensiek and Saxton (1982) class averages (field capacity at -33 kPa, wilting point at
# -1500 kPa), as tabulated in Mishra et al. (2018), HESS 22, table B1.
PUBLISHED = {
    "sand": (0.091, 0.033), "loamy_sand": (0.125, 0.055), "sandy_loam": (0.207, 0.095),
    "loam": (0.270, 0.117), "silt_loam": (0.330, 0.133), "silt": (0.370, 0.110),
    "sandy_clay_loam": (0.255, 0.148), "clay_loam": (0.318, 0.197), "silty_clay_loam": (0.366, 0.208),
    "sandy_clay": (0.339, 0.239), "silty_clay": (0.387, 0.250), "clay": (0.396, 0.272),
}


@pytest.mark.parametrize("soil_type", sorted(SOIL_WILTING_POINTS))
def test_every_built_in_wilting_point_is_below_its_field_capacity(soil_type):
    field_capacity, wilting_point = SOIL_WILTING_POINTS[soil_type]
    assert 0 < wilting_point < field_capacity < 1


@pytest.mark.parametrize("soil_type", sorted(PUBLISHED))
def test_the_texture_classes_hold_the_published_averages(soil_type):
    assert tuple(SOIL_WILTING_POINTS[soil_type]) == PUBLISHED[soil_type]


# --- thresholds -------------------------------------------------------------------------------------

def test_with_a_soil_type_the_wilting_point_keeps_its_ratio_to_the_measured_field_capacity():
    loam_fc, loam_wp = SOIL_WILTING_POINTS["loam"]

    result = calculate_soil_analysis_metrics(DRYING, field_capacity=loam_fc, wilting_point=loam_wp)

    assert result.field_capacity_measured and result.soil_type_used
    assert result.field_capacity == pytest.approx(0.30)
    assert result.wilting_point == pytest.approx(round(0.30 * loam_wp / loam_fc, 4))


def test_with_a_soil_type_the_stress_level_is_halfway_between_wilting_point_and_field_capacity():
    loam_fc, loam_wp = SOIL_WILTING_POINTS["loam"]

    result = calculate_soil_analysis_metrics(DRYING, field_capacity=loam_fc, wilting_point=loam_wp)

    assert settings.SOIL_TYPE_DEPLETION_FRACTION == 0.5
    assert result.stress_level == pytest.approx((result.field_capacity + result.wilting_point) / 2, abs=1e-4)
    # Days whose readings are all below the stress level (21.5 %): 19, 16, 13, 11, 10 and 9 %.
    assert result.no_of_stress_days == 6


def test_the_soil_type_changes_the_thresholds():
    sand = calculate_soil_analysis_metrics(DRYING, *SOIL_WILTING_POINTS["sand"])
    clay = calculate_soil_analysis_metrics(DRYING, *SOIL_WILTING_POINTS["clay"])

    assert sand.field_capacity == clay.field_capacity
    assert sand.wilting_point < clay.wilting_point
    assert sand.stress_level < clay.stress_level


def test_without_measured_field_capacity_the_soil_types_values_are_used_as_they_are():
    loam_fc, loam_wp = SOIL_WILTING_POINTS["loam"]

    result = calculate_soil_analysis_metrics(DRYING_WITHOUT_RAIN, field_capacity=loam_fc, wilting_point=loam_wp)

    assert not result.field_capacity_measured and result.soil_type_used
    assert result.field_capacity == loam_fc
    assert result.wilting_point == loam_wp
    assert result.stress_level == pytest.approx(round(loam_fc - 0.5 * (loam_fc - loam_wp), 4))


def test_without_a_soil_type_the_thresholds_come_from_the_readings_as_before():
    df = preprocess_dataset(DRYING)
    fc = calculate_field_capacity(df)

    result = calculate_soil_analysis_metrics(DRYING)

    assert result.field_capacity_measured and not result.soil_type_used
    # The earlier estimate: the wilting point just below the driest readings, the stress level just above.
    assert result.field_capacity == pytest.approx(fc)
    assert result.wilting_point == pytest.approx(round(fc * 0.25, 4))
    assert result.stress_level == pytest.approx(round(fc * 0.32, 4))


@pytest.mark.parametrize("field_capacity, wilting_point", [(0.18, 0.45), (0.30, 0.30), (0.30, 0.0), (0.30, None)])
def test_a_soil_type_whose_wilting_point_is_not_below_its_field_capacity_is_not_used(field_capacity, wilting_point):
    without = calculate_soil_analysis_metrics(DRYING)

    result = calculate_soil_analysis_metrics(DRYING, field_capacity=field_capacity, wilting_point=wilting_point)

    assert not result.soil_type_used
    assert (result.field_capacity, result.wilting_point, result.stress_level) == \
           (without.field_capacity, without.wilting_point, without.stress_level)


def test_without_readings_or_a_usable_soil_type_there_are_no_thresholds():
    df = preprocess_dataset(DRYING_WITHOUT_RAIN)

    assert root_zone_thresholds(df, None, 0.18, 0.45)[:3] == (0.0, 0.0, 0.0)


def test_the_chart_gets_the_same_thresholds_as_the_analysis():
    clay = SOIL_WILTING_POINTS["clay"]

    analysis = calculate_soil_analysis_metrics(DRYING, *clay)
    chart = calculate_irrigation_datapoints(DRYING, *clay)

    assert (chart.field_capacity, chart.wilting_point, chart.stress_level) == \
           (analysis.field_capacity, analysis.wilting_point, analysis.stress_level)
    assert (chart.field_capacity_measured, chart.soil_type_used) == (True, True)


# --- the migration for stored soil types ------------------------------------------------------------

MIGRATION = next((pathlib.Path(__file__).parents[2] / "alembic" / "versions").glob("66dedb78a6dc_*.py"))


def load_migration():
    spec = importlib.util.spec_from_file_location("soil_values_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def stored_soil_types():
    """A soil_type_values table as the service first filled it, plus one edited row and one added by a user."""
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text(
            "CREATE TABLE soil_type_values (soil_type VARCHAR UNIQUE, field_capacity FLOAT, wilting_point FLOAT)"))
        first_stored = {name: values[0] for name, values in load_migration().CORRECTIONS.items()}
        first_stored["loam"] = (0.28, 0.12)            # edited by someone: kept
        first_stored["vineyard_terrace"] = (0.25, 0.10)  # added by someone: kept
        for name, (fc, wp) in first_stored.items():
            connection.execute(sa.text("INSERT INTO soil_type_values VALUES (:n, :fc, :wp)"),
                               {"n": name, "fc": fc, "wp": wp})
    return engine


def run(engine, step):
    with engine.begin() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(load_migration(), step)()
        return {row[0]: (row[1], row[2]) for row in
                connection.execute(sa.text("SELECT soil_type, field_capacity, wilting_point FROM soil_type_values"))}


def test_the_migration_corrects_the_rows_still_holding_their_first_values(stored_soil_types):
    rows = run(stored_soil_types, "upgrade")

    for name, values in SOIL_WILTING_POINTS.items():
        if name != "loam":
            assert rows[name] == tuple(values), name
    assert rows["loam"] == (0.28, 0.12)
    assert rows["vineyard_terrace"] == (0.25, 0.10)


def test_the_migration_matches_the_built_in_table():
    corrections = load_migration().CORRECTIONS
    assert sorted(corrections) == sorted(SOIL_WILTING_POINTS)
    assert all(tuple(SOIL_WILTING_POINTS[name]) == new for name, (_, new) in corrections.items())


def test_the_downgrade_puts_the_first_values_back(stored_soil_types):
    run(stored_soil_types, "upgrade")

    rows = run(stored_soil_types, "downgrade")

    for name, (first, _) in load_migration().CORRECTIONS.items():
        if name != "loam":
            assert rows[name] == first, name
    assert rows["loam"] == (0.28, 0.12)
