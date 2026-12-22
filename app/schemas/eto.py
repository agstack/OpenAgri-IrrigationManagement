"""Schemas of ETo values and of the weather the nightly job calculates them from."""

import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict

from enum import Enum


class KcStage(str, Enum):
    """A crop's growth stage, which picks its coefficient: initial, mid-season or end."""
    kc_init = "KC_INIT"
    kc_mid = "KC_MID"
    kc_end = "KC_END"


class Calculation(BaseModel):
    """The ETo (mm) of one day; None when it isn't known."""
    model_config = ConfigDict(from_attributes=True)

    date: datetime.date
    value: Optional[float]


class EToResponse(BaseModel):
    """ETo values, one per day."""
    calculations: List[Calculation]



class EToInputData(BaseModel):
    """One day's weather for the ETo calculation: temperatures (°C), humidity (%), wind (m/s) and pressure."""
    t_min: float
    t_max: float
    t_mean: float
    rh_mean: float
    u_z: float
    p: float

    sea_level: int


class EtoCreate(BaseModel):
    """An ETo value to store for a location and day. NaN or infinity is refused: stored, it made the
    calculations endpoint fail for good."""
    model_config = ConfigDict(allow_inf_nan=False)

    date: datetime.date
    value: float

    location_id: int


class EtoUpdate(BaseModel):
    """A change to a stored ETo value (none are changed; needed by the shared database operations)."""
    pass


