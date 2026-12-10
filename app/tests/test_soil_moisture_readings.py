"""
Soil moisture datasets keep the time of each reading, and the analysis is correct with several
readings per day: rain is summed per day, soil moisture is averaged per day where a daily figure is
needed, and a day is counted once however many of its readings qualify.
"""
from datetime import datetime, timedelta

import pandas as pd
import pytest

from core import settings
from schemas import Dataset as DatasetScheme
from utils.soil_analysis import (
    calculate_field_capacity,
    calculate_irrigation_datapoints,
    calculate_soil_analysis_metrics,
    detect_irrigation_from_sm_response,
    detect_weighted_moisture,
    preprocess_dataset,
)

DEPTHS = (10, 20, 30, 40, 50, 60)


def reading(when, moisture=20.0, rain=0.0, dataset_id="field-1", **depths):
    """One reading with the same soil moisture (%) at every depth unless a depth is given."""
    values = {f"soil_moisture_{d}": depths.get(f"sm{d}", moisture) for d in DEPTHS}
    return DatasetScheme(dataset_id=dataset_id, date=when, rain=rain, temperature=20.0, humidity=60.0, **values)


def hourly(day, hours=24, **kwargs):
    start = datetime.fromisoformat(day)
    return [reading(start + timedelta(hours=h), **kwargs) for h in range(hours)]


# --- storing the time -------------------------------------------------------------------------------

def test_the_time_of_a_reading_is_kept():
    assert reading("2024-09-20 03:00:00").date == datetime(2024, 9, 20, 3, 0)


def test_a_date_without_a_time_is_midnight():
    assert reading("2024-09-20").date == datetime(2024, 9, 20, 0, 0)


@pytest.mark.parametrize("sent, stored", [
    ("2024-09-20T03:00:00Z", datetime(2024, 9, 20, 3, 0)),
    ("2024-09-20T03:00:00+02:00", datetime(2024, 9, 20, 1, 0)),
    ("2024-09-20T00:30:00+03:00", datetime(2024, 9, 19, 21, 30)),
])
def test_a_time_with_an_offset_is_stored_in_utc_without_the_offset(sent, stored):
    date = reading(sent).date
    assert date == stored
    assert date.tzinfo is None


def test_the_dataset_date_column_stores_date_and_time():
    sqlalchemy = pytest.importorskip("sqlalchemy")
    from models import Dataset

    assert isinstance(Dataset.__table__.c.date.type, sqlalchemy.DateTime)


# --- several readings per day -----------------------------------------------------------------------

def test_every_reading_of_a_day_is_kept():
    df = preprocess_dataset(hourly("2024-09-20"))

    assert len(df) == 24
    assert df.index[0] == pd.Timestamp("2024-09-20 00:00")
    assert df.index[-1] == pd.Timestamp("2024-09-20 23:00")


def test_of_two_readings_with_the_same_time_the_one_given_last_is_kept():
    data = [
        reading("2024-09-20 10:00", moisture=11.0),
        reading("2024-09-20 09:00", moisture=15.0),
        reading("2024-09-20 10:00", moisture=12.0),
    ]

    df = preprocess_dataset(data)

    assert list(df.index) == [pd.Timestamp("2024-09-20 09:00"), pd.Timestamp("2024-09-20 10:00")]
    assert df.loc[pd.Timestamp("2024-09-20 10:00"), "soil_moisture_10"] == 12.0


def test_rain_is_summed_per_day(monkeypatch):
    monkeypatch.setattr(settings, "LOW_DOSE_THRESHOLD_MM", 5.0)
    monkeypatch.setattr(settings, "HIGH_DOSE_THRESHOLD_MM", 5.0)
    data = hourly("2024-09-20") + hourly("2024-09-21") + hourly("2024-09-22")
    # 20 Sept: 0.5 + 1.0 + 1.5 = 3 mm (low dose); 21 Sept: 2 + 3 + 1 + 2 = 8 mm (high dose); 22 Sept: dry
    rain = {"2024-09-20 06:00": 0.5, "2024-09-20 07:00": 1.0, "2024-09-20 15:00": 1.5,
            "2024-09-21 01:00": 2.0, "2024-09-21 02:00": 3.0, "2024-09-21 03:00": 1.0, "2024-09-21 20:00": 2.0}
    for r in data:
        r.rain = rain.get(r.date.strftime("%Y-%m-%d %H:%M"), 0.0)

    result = calculate_soil_analysis_metrics(data)

    assert result.precipitation_events == 2
    assert result.precipitation_events_dates == [datetime(2024, 9, 20), datetime(2024, 9, 21)]
    assert result.irrigation_events_dates == [datetime(2024, 9, 20)]
    assert datetime(2024, 9, 21) in result.high_dose_irrigation_events_dates
    assert datetime(2024, 9, 20) not in result.high_dose_irrigation_events_dates
    assert result.time_period == [datetime(2024, 9, 20, 0, 0), datetime(2024, 9, 22, 23, 0)]


def test_daily_soil_moisture_is_the_mean_of_the_days_readings():
    # 20 Sept dry all day; 21 Sept dry but for one wet reading at 23:00; 22 Sept wet all day.
    data = hourly("2024-09-20", moisture=10.0) + hourly("2024-09-21", hours=23, moisture=10.0)
    data += [reading("2024-09-21 23:00", moisture=30.0)] + hourly("2024-09-22", moisture=30.0)
    df = preprocess_dataset(data)
    no_rain = df["rain"].resample("1D").sum()

    rises = detect_irrigation_from_sm_response(df, no_rain, high_dose_threshold_mm=5.0, sm_jump_pct=3.0)

    # The single wet reading only lifts 21 Sept's mean by under 1 point; the jump shows on 22 Sept.
    assert list(rises.index) == [pd.Timestamp("2024-09-22")]


def test_a_depth_missing_from_one_reading_does_not_lower_its_weighted_moisture():
    data = [reading("2024-09-20 00:00", moisture=0.0, sm10=20.0, sm20=20.0),
            reading("2024-09-20 01:00", moisture=0.0, sm10=20.0, sm20=0.0),  # 0 means no reading
            reading("2024-09-20 02:00", moisture=0.0, sm10=20.0, sm20=20.0)]

    weighted = detect_weighted_moisture(preprocess_dataset(data))

    assert list(weighted.round(6)) == [0.2, 0.2, 0.2]


def test_stress_and_saturation_count_each_day_once():
    # 24 readings a day: very dry, then moderate, then wetter than field capacity.
    data = hourly("2024-09-20", moisture=10.0) + hourly("2024-09-21", moisture=25.0) + hourly("2024-09-22", moisture=35.0)

    result = calculate_soil_analysis_metrics(data, field_capacity=0.30, wilting_point=0.15)

    assert result.field_capacity == 0.30
    assert result.stress_dates == [datetime(2024, 9, 20)]
    assert result.no_of_stress_days == 1
    assert result.saturation_dates == [datetime(2024, 9, 22)]
    assert result.number_of_saturation_days == 1


def test_the_chart_gets_every_reading():
    data = hourly("2024-09-20") + hourly("2024-09-21")

    result = calculate_irrigation_datapoints(data)

    assert len(result.data_points) == 48
    assert result.data_points[3].date == datetime(2024, 9, 20, 3, 0)


# --- rain events for field capacity ----------------------------------------------------------------

def test_rain_over_several_hourly_readings_is_one_event():
    # 2 mm in each of three hours: one 6 mm event, enough for a field capacity estimate on its own.
    data = hourly("2024-09-20", moisture=15.0)
    for r in data:
        if r.date.hour in (10, 11, 12):
            r.rain = 2.0
        if r.date.hour >= 13:
            for d in DEPTHS:
                setattr(r, f"soil_moisture_{d}", 30.0)
    df = preprocess_dataset(data)

    fc = calculate_field_capacity(df, rain_threshold_mm=5.0, time_window_hours=24, rain_zero_tolerance=0.1)

    assert fc == pytest.approx(0.30)


def test_rain_on_consecutive_daily_readings_is_one_event():
    # One reading a day, as in datasets uploaded before times were stored.
    data = [reading("2024-09-20", rain=3.0, moisture=15.0),
            reading("2024-09-21", rain=3.0, moisture=30.0),
            reading("2024-09-22", moisture=28.0)]
    df = preprocess_dataset(data)

    fc = calculate_field_capacity(df, rain_threshold_mm=5.0, time_window_hours=24, rain_zero_tolerance=0.1)

    assert fc == pytest.approx(0.30)
