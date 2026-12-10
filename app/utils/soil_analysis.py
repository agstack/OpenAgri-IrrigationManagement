"""The soil moisture analysis: rain and irrigation events, field capacity, stress and saturation."""

import logging
from typing import List, Dict, Union, Tuple, Optional

from schemas import Dataset as DatasetScheme
from schemas import DatasetAnalysis, IrrigationDatapoints, DataPoints

from datetime import datetime

from core import settings

from typing import cast

import pandas as pd
import numpy as np

import re

logger = logging.getLogger(__name__)

_SM_PATTERN = re.compile(r'(?i)soil.?moisture.?(\d+)', re.IGNORECASE)

_NUMBERED_DEPTH_MAP = {1: 10, 2: 30, 3: 40, 4: 50, 5: 20, 6: 60}

def _extract_sm_cols(df: pd.DataFrame) -> Dict[int, str]:
    """Return {depth_int: column_name} for every soil moisture column in df.

    Works regardless of the naming convention used by model_dump().

    Matches all of: soil_moisture_10, soilMoisture10, Soil_Moisture_10,
                    soil_moisture_10cm, Soil Moisture 10cm (%), ...
    """
    result = {}
    for col in df.columns:
        m = _SM_PATTERN.search(str(col))
        if m:
            raw_num = int(m.group(1))
            depth = _NUMBERED_DEPTH_MAP[raw_num] if raw_num in _NUMBERED_DEPTH_MAP and raw_num <= 6 else raw_num
            result[depth] = col

    return result


def _replace_zero_sm_with_nan(df: pd.DataFrame) -> pd.DataFrame:
    sm_cols = _extract_sm_cols(df)
    for col in sm_cols.values():
        df[col] = df[col].replace(0.0, np.nan)

    return df


def _is_cumulative_rain(rain_series: pd.Series,
                        cumulative_threshold: float = 0.90) -> bool:
    """Auto-detect whether the rain column is a cumulative tipping-bucket counter.

    A cumulative counter broadcasts the same value repeatedly between tips.
    If >= `cumulative_threshold` fraction of non-zero readings have diff == 0
    the series is considered cumulative.
    """
    nonzero = rain_series[rain_series > 0]
    if nonzero.empty:
        return False
    zero_diffs = (rain_series.diff()[rain_series > 0] == 0).sum()
    return (zero_diffs / len(nonzero)) >= cumulative_threshold


def decode_tipping_bucket_rain(rain_series: pd.Series) -> pd.Series:
    """Convert a cumulative tipping-bucket counter into per-interval increments."""
    increments = rain_series.diff().clip(lower=0)
    increments.iloc[0] = 0
    return increments


def preprocess_dataset(data: List[DatasetScheme]) -> pd.DataFrame:
    """Standard preprocessing: convert to DataFrame, set timestamp index, fill missing rain.

    Every reading is kept, however many there are per day; per-day figures are aggregated later
    (rain summed, soil moisture averaged). Only readings with exactly the same time are duplicates
    (e.g. a file uploaded twice): the one that comes last in `data` is kept.
    """
    data_dict = [item.model_dump() for item in data]
    df = pd.DataFrame(data_dict)

    df.rename(columns={'date': 'timestamp'}, inplace=True)
    df['timestamp'] = pd.to_datetime(df['timestamp'])
    df.set_index('timestamp', inplace=True)

    # A stable sort keeps duplicates in their given order, so 'last' is the one given last.
    df.sort_index(inplace=True, kind='stable')
    df = df[~df.index.duplicated(keep='last')]

    df = _replace_zero_sm_with_nan(df)

    df['rain'] = df['rain'].fillna(0)

    if _is_cumulative_rain(df['rain']):
        logger.info("Rain column detected as cumulative tipping-bucket — decoding to increments.")
        df['rain'] = decode_tipping_bucket_rain(df['rain'])
    else:
        logger.info("Rain column detected as per-interval increments — no decoding needed.")

    return df


def weighted_average(values: List[Tuple[int, float]], weights: Dict[int, float]) -> Optional[float]:
    """Compute weighted average across depths given [(depth, value), ...]."""
    total, weight_sum = 0.0, 0.0
    for depth, val in values:
        if depth in weights and val is not None and pd.notna(val):
            total += weights[depth] * val
            weight_sum += weights[depth]
    return round(total / weight_sum, 4) if weight_sum else None


def _log_active_depths(sm_cols: Dict[int, str], df: pd.DataFrame) -> None:
    active = [col for col in sm_cols.values() if df[col].notna().any()]
    missing = [col for col in sm_cols.values() if not df[col].notna().any()]
    logger.info("Active soil moisture depths : %s", active)
    if missing:
        logger.info("Depths with no data (all NaN): %s - excluded from calculations", missing)


def calculate_field_capacity(
    df: pd.DataFrame,
    rain_threshold_mm=settings.RAIN_THRESHOLD_MM,
    time_window_hours=settings.FIELD_CAPACITY_WINDOW_HOURS,
    rain_zero_tolerance=settings.RAIN_ZERO_TOLERANCE
) -> Union[float, None]:
    """Calculates weighted field capacity from the peak soil moisture after each large enough rain event.

    A rain event is a run of consecutive rainy readings, its rain the sum of theirs.
    """
    sm_cols = _extract_sm_cols(df)
    if not sm_cols:
        logger.warning("No soil moisture columns detected. Check schema field names.")
        return None

    _log_active_depths(sm_cols, df)

    # Fill within-depth gaps; all-NaN columns remain all-NaN (skipped later)
    for col in sm_cols.values():
        df[col] = df[col].ffill().bfill()

    temp_df = df[['rain']].copy()
    temp_df['is_raining'] = temp_df['rain'] > rain_zero_tolerance
    temp_df['rain_group'] = (temp_df['is_raining'] != temp_df['is_raining'].shift()).cumsum()

    rain_events = temp_df[temp_df['is_raining']].groupby('rain_group')

    field_capacity_candidates: Dict[str, List[float]] = {col: [] for col in sm_cols.values()}

    for _, event in rain_events:
        total_rain = event['rain'].sum()
        if total_rain < rain_threshold_mm:
            continue

        end_of_rain = event.index[-1]
        search_period = df.loc[end_of_rain: end_of_rain + pd.Timedelta(hours=time_window_hours)]

        if search_period.empty:
            continue

        for col in sm_cols.values():
            # dropna() ensures NaN from all-NaN columns never enters candidates
            valid = search_period[col].dropna()
            if not valid.empty:
                field_capacity_candidates[col].append(float(valid.max()))

    if not any(field_capacity_candidates.values()):
        logger.warning(
            "No qualifying rain events found for field capacity calculation. "
            "Current RAIN_THRESHOLD_MM=%s. Consider lowering it.", rain_threshold_mm
        )
        return None

    final_field_capacity = {
        depth: (float(np.median(field_capacity_candidates[col])) / 100)
        if field_capacity_candidates[col] else None
        for depth, col in sm_cols.items()
    }

    fc_list: List[Tuple[int, float]] = [
        (depth, cast(float, val))
        for depth, val in final_field_capacity.items()
        if val is not None and pd.notna(val)
    ]

    return weighted_average(fc_list, settings.GLOBAL_WEIGHTS)


def detect_weighted_moisture(df: pd.DataFrame) -> pd.Series:
    """Compute vectorized weighted soil moisture across all timestamps."""
    sm_cols = _extract_sm_cols(df)
    valid_depths = [
        depth for depth, col in sm_cols.items()
        if depth in settings.GLOBAL_WEIGHTS and df[col].notna().any()
    ]
    if not valid_depths:
        return pd.Series([], dtype=float)

    weights = np.array([settings.GLOBAL_WEIGHTS[d] for d in valid_depths])
    soil_cols = [sm_cols[d] for d in valid_depths]

    moisture_values = df[soil_cols].div(100)
    weighted_sum = moisture_values.mul(weights, axis=1).sum(axis=1)
    # Normalise each reading to the depths it actually has: a depth missing from one reading must not
    # pull that reading (and the day's average) down. A reading with no depth at all becomes NaN.
    present_weight = moisture_values.notna().mul(weights, axis=1).sum(axis=1)
    return weighted_sum / present_weight.where(present_weight > 0)


def detect_irrigation_from_sm_response(
        df: pd.DataFrame,
        daily_rain: pd.Series,
        high_dose_threshold_mm: float,
        sm_jump_pct: float = settings.SM_IRRIGATION_JUMP_PCT,
        gauge_blackout_days: int = settings.SM_GAUGE_BLACKOUT_DAYS,
) -> pd.Series:
    """Days the weighted soil moisture rose by at least `sm_jump_pct` points without rain.

    Days with heavy rain on the gauge, and the following `gauge_blackout_days`, are left out, so this finds
    irrigation the rain gauge didn't catch. Returns each such day's rise.
    """
    weighted_moisture = detect_weighted_moisture(df)
    if weighted_moisture.empty:
        return pd.Series(dtype=float)

    # One value per day, the mean of that day's readings, however many there are.
    daily_sm = (weighted_moisture * 100).resample('1D').mean()
    daily_sm_rise = daily_sm.diff()

    sm_jump_days = daily_sm_rise[daily_sm_rise >= sm_jump_pct].index

    gauge_high_days = daily_rain[daily_rain >= high_dose_threshold_mm].index
    blackout: set = set()
    for d in gauge_high_days:
        for offset in range(gauge_blackout_days + 1):
            blackout.add((d + pd.Timedelta(days=offset)).normalize())

    missed_days = sm_jump_days[~sm_jump_days.isin(blackout)]
    return daily_sm_rise.loc[missed_days]


def detect_weighted_stress_days(df: pd.DataFrame, weighted_fc: float,
                                stress_threshold_fraction=settings.STRESS_THRESHOLD_FRACTION) -> List[datetime]:
    """Vectorized detection of stress days."""
    if not weighted_fc:
        return []
    weighted_moisture = detect_weighted_moisture(df)
    stress_threshold = weighted_fc * stress_threshold_fraction
    return weighted_moisture[weighted_moisture < stress_threshold].index.tolist()


def detect_weighted_oversaturation(df: pd.DataFrame, weighted_fc: float) -> List[datetime]:
    """Vectorized detection of oversaturation days."""
    if not weighted_fc:
        return []
    weighted_moisture = detect_weighted_moisture(df)
    return weighted_moisture[weighted_moisture > weighted_fc].index.tolist()


def suggest_wilting_point_fraction(df: pd.DataFrame,
                                   field_capacity: float,
                                   baseline_wp_fraction: float = 0.5) -> float:
    """A wilting point as a share of field capacity, lowered below the baseline when the soil got drier."""
    if field_capacity is None or field_capacity == 0:
        return baseline_wp_fraction

    weighted_moisture = detect_weighted_moisture(df)
    if weighted_moisture.empty:
        return baseline_wp_fraction

    historical_min = weighted_moisture.quantile(0.01)
    observed_min_fraction = historical_min / field_capacity

    if observed_min_fraction < baseline_wp_fraction:
        suggested_wp = max(0.1, observed_min_fraction - 0.05)
        return round(suggested_wp, 2)

    return baseline_wp_fraction


def suggest_stress_threshold_fraction(df: pd.DataFrame,
                                      field_capacity: float,
                                      wilting_point_fraction: float) -> float:
    """Auto-tune stress threshold, always strictly above the wilting point."""
    if field_capacity is None or field_capacity == 0:
        return 0.5

    weighted_moisture = detect_weighted_moisture(df)
    if weighted_moisture.empty:
        return 0.5

    driest_p05 = weighted_moisture.quantile(0.05)
    suggested_fraction = driest_p05 / field_capacity

    min_safe_fraction = wilting_point_fraction + 0.05
    suggested_fraction = max(min_safe_fraction, min(0.85, suggested_fraction))

    return round(suggested_fraction + 0.02, 2)


def usable_soil_type(field_capacity: Optional[float], wilting_point: Optional[float]) -> bool:
    """A soil type's values can be used when both are given and the wilting point is below the field capacity."""
    return (field_capacity is not None and wilting_point is not None
            and 0 < wilting_point < field_capacity)


def root_zone_thresholds(df: pd.DataFrame,
                         measured_fc: Optional[float],
                         field_capacity: Optional[float] = None,
                         wilting_point: Optional[float] = None) -> Tuple[float, float, float, float, bool]:
    """The root zone's field capacity, wilting point and stress level, as shares of the soil volume.

    Also the stress level as a share of field capacity, and whether the soil type was used.

    Field capacity is the one measured from the readings (the moisture after rain has drained) whenever
    they allow it: sensors are not always calibrated to the true water content, and a measured value keeps
    all three thresholds on the sensor's own scale. Without one, the soil type's field capacity is used.

    With a soil type, the wilting point keeps the soil type's ratio to field capacity, and the stress level
    lies where plants have used SOIL_TYPE_DEPLETION_FRACTION of the water between the two (FAO-56: readily
    available water = p x total available water). Without a usable soil type, both are estimated from the
    driest readings.
    """
    soil_used = usable_soil_type(field_capacity, wilting_point)
    if measured_fc is not None:
        weighted_fc = measured_fc
    elif soil_used:
        weighted_fc = cast(float, field_capacity)
    else:
        return 0.0, 0.0, 0.0, settings.STRESS_THRESHOLD_FRACTION, False

    if weighted_fc <= 0:
        return 0.0, 0.0, 0.0, settings.STRESS_THRESHOLD_FRACTION, False

    if soil_used:
        wp_fraction = cast(float, wilting_point) / cast(float, field_capacity)
        stress_fraction = 1 - settings.SOIL_TYPE_DEPLETION_FRACTION * (1 - wp_fraction)
    else:
        wp_fraction = suggest_wilting_point_fraction(df, weighted_fc, 0.5)
        stress_fraction = suggest_stress_threshold_fraction(df, weighted_fc, wp_fraction)

    return weighted_fc, weighted_fc * wp_fraction, weighted_fc * stress_fraction, stress_fraction, soil_used


def calculate_soil_analysis_metrics(dataset: List[DatasetScheme],
                                    field_capacity: Optional[float] = None,
                                    wilting_point: Optional[float] = None) -> DatasetAnalysis:
    """The full analysis of a dataset's readings, with a soil type's limits when given."""
    df = preprocess_dataset(dataset)

    start_date = df.index.min().isoformat()
    end_date = df.index.max().isoformat()

    # Rain per calendar day: the sum of that day's readings (already per-interval amounts).
    daily_rain = df['rain'].resample("1D").sum()

    irrigation_series = daily_rain[
        (daily_rain > 0) & (daily_rain < settings.LOW_DOSE_THRESHOLD_MM)
        ]
    irrigation_events_detected = irrigation_series.count()
    irrigation_events_dates = [d.isoformat() for d in irrigation_series.index]

    precipitation_series = daily_rain[daily_rain > 0]
    precipitation_events = precipitation_series.count()
    precipitation_events_dates = [d.isoformat() for d in precipitation_series.index]

    gauge_high_dose = daily_rain[daily_rain >= settings.HIGH_DOSE_THRESHOLD_MM]
    sm_detected = detect_irrigation_from_sm_response(
        df,
        daily_rain,
        high_dose_threshold_mm=settings.HIGH_DOSE_THRESHOLD_MM,
        sm_jump_pct=settings.SM_IRRIGATION_JUMP_PCT,
        gauge_blackout_days=settings.SM_GAUGE_BLACKOUT_DAYS
    )

    all_high_dose_dates = sorted(gauge_high_dose.index.union(sm_detected.index))
    high_dose_irrigation_events = len(all_high_dose_dates)
    high_dose_irrigation_events_dates = [d.isoformat() for d in all_high_dose_dates]


    calculated_fc = calculate_field_capacity(df)
    weighted_fc, wilting_point_val, stress_level, stress_threshold_fraction, soil_type_used = \
        root_zone_thresholds(df, calculated_fc, field_capacity, wilting_point)

    oversaturation_dates = detect_weighted_oversaturation(df, weighted_fc)
    stress_dates = detect_weighted_stress_days(df, weighted_fc, stress_threshold_fraction)

    # A day counts once, however many of its readings were above field capacity or below the stress level.
    distinct_saturation_dates = sorted({
        datetime(d.year, d.month, d.day) for d in oversaturation_dates
    })
    distinct_stress_dates = sorted({
        datetime(d.year, d.month, d.day) for d in stress_dates
    })

    return DatasetAnalysis(
        dataset_id=getattr(dataset[0], "dataset_id", "unknown") if dataset else "unknown",
        time_period=[start_date, end_date],
        irrigation_events_detected=irrigation_events_detected,
        irrigation_events_dates=irrigation_events_dates,
        precipitation_events=precipitation_events,
        precipitation_events_dates=precipitation_events_dates,
        high_dose_irrigation_events=high_dose_irrigation_events,
        high_dose_irrigation_events_dates=high_dose_irrigation_events_dates,
        field_capacity=weighted_fc if weighted_fc is not None else 0.0,
        wilting_point=round(wilting_point_val, 4),
        stress_level=round(stress_level, 4),
        field_capacity_measured=calculated_fc is not None,
        soil_type_used=soil_type_used,
        number_of_saturation_days=len(distinct_saturation_dates),
        saturation_dates=distinct_saturation_dates,
        no_of_stress_days=len(distinct_stress_dates),
        stress_dates=distinct_stress_dates,
    )


def calculate_irrigation_datapoints(dataset: List[DatasetScheme],
                                    field_capacity: Optional[float] = None,
                                    wilting_point: Optional[float] = None) -> IrrigationDatapoints:
    """The irrigation chart of a dataset: its readings, high-dose irrigation days and the soil's limits."""
    df = preprocess_dataset(dataset)

    daily_rain = df['rain'].resample("1D").sum()

    gauge_high_dose = daily_rain[daily_rain >= settings.HIGH_DOSE_THRESHOLD_MM]
    sm_detected = detect_irrigation_from_sm_response(
        df,
        daily_rain,
        high_dose_threshold_mm=settings.HIGH_DOSE_THRESHOLD_MM,
        sm_jump_pct=settings.SM_IRRIGATION_JUMP_PCT,
        gauge_blackout_days=settings.SM_GAUGE_BLACKOUT_DAYS
    )

    all_high_dose_dates = sorted(gauge_high_dose.index.union(sm_detected.index))
    high_dose_irrigation_events_dates = [d.isoformat() for d in all_high_dose_dates]

    all_soil_cols = [
        'soil_moisture_10', 'soil_moisture_20', 'soil_moisture_30',
        'soil_moisture_40', 'soil_moisture_50', 'soil_moisture_60'
    ]

    available_soil_cols = [col for col in all_soil_cols if col in df.columns]

    df_data_points = df[available_soil_cols].reset_index().rename(columns={'timestamp': 'date'})

    df_data_points.replace({np.nan: None}, inplace=True)
    data_records = df_data_points.to_dict('records')

    data_points_list = [DataPoints(**record) for record in data_records]

    calculated_fc = calculate_field_capacity(df)
    weighted_fc, wilting_point_val, stress_level, stress_threshold_fraction, soil_type_used = \
        root_zone_thresholds(df, calculated_fc, field_capacity, wilting_point)

    return IrrigationDatapoints(
        high_dose_irrigation_days=high_dose_irrigation_events_dates,
        data_points=data_points_list,
        field_capacity=weighted_fc if weighted_fc is not None else 0.0,
        wilting_point=round(wilting_point_val, 4),
        stress_level=round(stress_level, 4),
        field_capacity_measured=calculated_fc is not None,
        soil_type_used=soil_type_used,
    )
