"""Schemas of soil moisture readings, their analysis, the depth weights and soil types."""

import math
import re
import uuid

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator, field_validator
from typing import Annotated, List, Optional
from datetime import datetime, timezone


# A dataset's name is its id and goes into URLs (/dataset/{name}/analysis/ ...), so it is kept to
# characters that need no special handling there: letters, digits, spaces, "_" and "-".
DATASET_NAME_MAX_LENGTH = 64
_DATASET_NAME_CHARACTERS = re.compile(r"[\w -]+")  # \w: letters and digits in any script, and "_"
# Routes under /dataset/ that would answer instead of a dataset with this name.
RESERVED_DATASET_NAMES = ("weights", "soil-types", "soil-moisture")


def dataset_name_problem(name: str) -> Optional[str]:
    """Why `name` (already trimmed) can't be a dataset's name, or None when it can."""
    if not name:
        return "The dataset name is empty."
    if len(name) > DATASET_NAME_MAX_LENGTH:
        return "The dataset name has {} characters; use at most {}.".format(len(name), DATASET_NAME_MAX_LENGTH)
    if not _DATASET_NAME_CHARACTERS.fullmatch(name):
        return "Use only letters, digits, spaces, underscores (_) and hyphens (-) in the dataset name."
    if name.lower() in RESERVED_DATASET_NAMES:
        return "'{}' can't be a dataset name; it is used for another part of the service.".format(name)
    return None


def nan_as_text(value):
    """For mode="before" validators on numbers of models with allow_inf_nan=False.

    NaN and infinity, which Python's JSON reader accepts, are handed on as text ("nan", "inf"): they are still refused
    ("Input should be a finite number"), but the 422 answer, which repeats the input, can be written as JSON. As numbers
    they would make writing it fail, turning the 422 into a 500.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def wilting_point_problem(field_capacity: float, wilting_point: float) -> Optional[str]:
    """Why the wilting point can't be used with this field capacity, or None when it can.

    The wilting point is the water left when plants can no longer draw any, so it must be lower than
    the field capacity.
    """
    if wilting_point >= field_capacity:
        return "The wilting point ({}) must be lower than the field capacity ({}).".format(
            wilting_point, field_capacity)
    return None


class WeightScheme(BaseModel):
    """The weight of each depth (10 to 60 cm) in the soil moisture analysis; together they make 1."""
    val_10: float = Field(..., alias='10')
    val_20: float = Field(..., alias='20')
    val_30: float = Field(..., alias='30')
    val_40: float = Field(..., alias='40')
    val_50: float = Field(..., alias='50')
    val_60: float = Field(..., alias='60')

    @model_validator(mode='after')
    def check_sum_is_one(self) -> "WeightScheme":
        """After the individual fields are validated, this function checks if their sum is approximately 1.0."""
        all_values = self.__dict__.values()
        total = sum(all_values)

        if not math.isclose(total, 1.0):
            raise ValueError(f"The sum of all values must be 1.0, but it is {total:.8f}")

        return self


class Dataset(BaseModel):
    """One soil moisture reading: moisture at six depths (%), rain (mm), temperature (°C) and humidity (%)."""
    model_config = ConfigDict(from_attributes=True)

    dataset_id: str
    date: datetime
    soil_moisture_10: Optional[float] = 0.0
    soil_moisture_20: Optional[float] = 0.0
    soil_moisture_30: Optional[float] = 0.0
    soil_moisture_40: Optional[float] = 0.0
    soil_moisture_50: Optional[float] = 0.0
    soil_moisture_60: Optional[float] = 0.0
    rain: float
    temperature: float
    humidity: float

    @field_validator("date")
    @classmethod
    def time_without_offset(cls, value: datetime) -> datetime:
        """Readings are stored with their date and time, without a time zone.

        A time sent without an offset (e.g. "2024-09-20 03:00:00") is kept as it is; one with an offset ("...Z",
        "...+02:00") is converted to UTC first, so the database never has to guess what the offset meant.
        """
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


# Possible values for an uploaded reading; the dashboard's upload checks use the same limits.
SoilMoisturePercent = Annotated[float, Field(ge=0, le=100)]


class DatasetUpload(Dataset):
    """One uploaded reading.

    Unlike `Dataset`, which also reads the readings stored before these checks, every value is required and must be
    possible: soil moisture and humidity 0-100 %, rain 0 or more, temperature -90 to 70 °C, and no NaN or infinity. The
    dataset name is trimmed and checked by dataset_name_problem().
    """
    model_config = ConfigDict(allow_inf_nan=False)

    dataset_id: str
    soil_moisture_10: SoilMoisturePercent
    soil_moisture_20: SoilMoisturePercent
    soil_moisture_30: SoilMoisturePercent
    soil_moisture_40: SoilMoisturePercent
    soil_moisture_50: SoilMoisturePercent
    soil_moisture_60: SoilMoisturePercent
    rain: float = Field(ge=0)
    temperature: float = Field(ge=-90, le=70)
    humidity: float = Field(ge=0, le=100)

    _nan_as_text = field_validator(
        "soil_moisture_10", "soil_moisture_20", "soil_moisture_30", "soil_moisture_40", "soil_moisture_50",
        "soil_moisture_60", "rain", "temperature", "humidity", mode="before")(nan_as_text)

    @field_validator("dataset_id")
    @classmethod
    def check_dataset_name(cls, value: str) -> str:
        """Refuses a dataset name that isn't 1 to 64 letters, digits, spaces, '_' or '-', or is reserved."""
        value = value.strip()
        problem = dataset_name_problem(value)
        if problem:
            raise ValueError(problem)
        return value


class DatasetAnalysis(BaseModel):
    """The analysis of a dataset: events, field capacity, wilting point, stress level and the days too wet or dry."""
    dataset_id: str
    time_period: List[datetime]
    irrigation_events_detected: int
    irrigation_events_dates: List[datetime]
    precipitation_events: int
    precipitation_events_dates: List[datetime]
    high_dose_irrigation_events: int
    high_dose_irrigation_events_dates: List[datetime]
    field_capacity: float
    wilting_point: float
    stress_level: float
    # Whether field capacity was measured from the readings, and whether the chosen soil type set the
    # wilting point and stress level (see utils.soil_analysis.root_zone_thresholds).
    field_capacity_measured: bool = False
    soil_type_used: bool = False
    number_of_saturation_days: int
    saturation_dates: List[datetime]
    no_of_stress_days: int
    stress_dates: List[datetime]


class DataPoints(BaseModel):
    """A reading's soil moisture at each depth, for the irrigation chart."""
    date: datetime
    soil_moisture_10: Optional[float] = 0.0
    soil_moisture_20: Optional[float] = 0.0
    soil_moisture_30: Optional[float] = 0.0
    soil_moisture_40: Optional[float] = 0.0
    soil_moisture_50: Optional[float] = 0.0
    soil_moisture_60: Optional[float] = 0.0


class IrrigationDatapoints(BaseModel):
    """The irrigation chart: the readings, the high-dose irrigation days and the soil's limits."""
    high_dose_irrigation_days: List[datetime]
    data_points: List[DataPoints]
    field_capacity: float
    wilting_point: float
    stress_level: float
    # Whether field capacity was measured from the readings, and whether the chosen soil type set the
    # wilting point and stress level (see utils.soil_analysis.root_zone_thresholds).
    field_capacity_measured: bool = False
    soil_type_used: bool = False


# Trimmed before its length is checked, so a name of only spaces is refused as empty.
SoilTypeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
# Shares of the soil volume, so strictly between 0 and 1.
SoilWaterShare = Annotated[float, Field(gt=0, lt=1)]


class SoilTypeCreate(BaseModel):
    """A new soil type: a name, and a wilting point below its field capacity."""
    model_config = ConfigDict(allow_inf_nan=False)

    soil_type: SoilTypeName
    field_capacity: SoilWaterShare
    wilting_point: SoilWaterShare

    _nan_as_text = field_validator("field_capacity", "wilting_point", mode="before")(nan_as_text)

    @field_validator("soil_type")
    @classmethod
    def normalize_soil_type(cls, v: str) -> str:
        """The name in lower case, with spaces as underscores."""
        return v.lower().replace(" ", "_")

    @model_validator(mode="after")
    def wilting_point_below_field_capacity(self) -> "SoilTypeCreate":
        """Refuses a wilting point that isn't below the field capacity."""
        problem = wilting_point_problem(self.field_capacity, self.wilting_point)
        if problem:
            raise ValueError(problem)
        return self


class SoilTypeUpdate(BaseModel):
    """Only the fields sent are changed.

    The wilting point is compared with the field capacity by the endpoint, against the stored value of whichever of the
    two isn't sent.
    """
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    soil_type: Optional[SoilTypeName] = None
    field_capacity: Optional[SoilWaterShare] = None
    wilting_point: Optional[SoilWaterShare] = None

    _nan_as_text = field_validator("field_capacity", "wilting_point", mode="before")(nan_as_text)

    @field_validator("soil_type", "field_capacity", "wilting_point")
    @classmethod
    def not_null(cls, value):
        """Refuses null for a field: a field left out is kept, but none can be emptied."""
        # Leaving a field out keeps it; null would empty a column that must have a value.
        if value is None:
            raise ValueError("can be left out but not set to null")
        return value

    @field_validator("soil_type")
    @classmethod
    def normalize_soil_type(cls, v: Optional[str]) -> Optional[str]:
        """The name in lower case, with spaces as underscores."""
        return v.lower().replace(" ", "_") if v is not None else v

    @model_validator(mode="after")
    def check_at_least_one_field(self) -> "SoilTypeUpdate":
        """Refuses a change that changes nothing."""
        if self.soil_type is None and self.field_capacity is None and self.wilting_point is None:
            raise ValueError("At least one field must be provided to update")
        return self


class SoilTypeValuesScheme(BaseModel):
    """A soil type as stored, with its id."""
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    soil_type: str
    field_capacity: float
    wilting_point: float
