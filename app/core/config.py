"""The service's settings, read from the environment, and the built-in soil types."""

from typing import Optional, Any, List

from password_validator import PasswordValidator
from pydantic import field_validator, AnyHttpUrl
from pydantic_settings import BaseSettings
from os import path

# Built-in soil types: "soil_type": [field capacity, wilting point], both as shares of the soil volume
# (m3/m3), the wilting point always below the field capacity. The texture classes use the class averages
# of Rawls, Brakensiek and Saxton (1982), "Estimation of soil water properties", Transactions of the ASAE
# 25(5), 1316-1320 (field capacity at -33 kPa, wilting point at -1500 kPa), as tabulated with silt in
# Mishra et al. (2018), HESS 22, 4935-4957, table B1. Peat and chalk are not texture classes and have no
# such average: they keep this table's earlier field capacity, and their wilting point is its earlier
# share of that field capacity (peat 0.40, chalk 0.45) turned into a share of the soil volume.
# How long to wait for GateKeeper (sign-in, token checks, registration) before giving up, in seconds.
GATEKEEPER_TIMEOUT_SECONDS = 30

SOIL_WILTING_POINTS = {
    "sand": [0.091, 0.033],
    "loamy_sand": [0.125, 0.055],
    "sandy_loam": [0.207, 0.095],
    "loam": [0.270, 0.117],
    "silt_loam": [0.330, 0.133],
    "silt": [0.370, 0.110],
    "sandy_clay_loam": [0.255, 0.148],
    "clay_loam": [0.318, 0.197],
    "silty_clay_loam": [0.366, 0.208],
    "sandy_clay": [0.339, 0.239],
    "silty_clay": [0.387, 0.250],
    "clay": [0.396, 0.272],
    "peat": [0.60, 0.24],
    "chalk": [0.18, 0.081]
}

class Settings(BaseSettings):
    """Every setting of the service; each can be set by an environment variable of the same name."""
    CORS_ORIGINS: List[AnyHttpUrl] | List[str] = ["*"]

    PROJECT_ROOT: str = path.dirname(path.dirname(path.realpath(__file__)))

    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_DB: str = "irrigation"
    POSTGRES_HOST: str = "irrigation_db"
    POSTGRES_PORT: int = 5432

    SQLALCHEMY_DATABASE_URI: Optional[str] = None

    @field_validator("SQLALCHEMY_DATABASE_URI", mode="before")
    @classmethod
    def assemble_db_connection(cls, v: Optional[str], info) -> Any:
        """The database URL: the one given, else one built from the POSTGRES_* settings."""
        if isinstance(v, str):
            return v
        # Built from the settings above (defaults included), which are validated before this field.
        d = info.data
        return "postgresql+psycopg2://{}:{}@{}:{}/{}".format(
            d.get("POSTGRES_USER"), d.get("POSTGRES_PASSWORD"), d.get("POSTGRES_HOST"),
            d.get("POSTGRES_PORT"), d.get("POSTGRES_DB"),
        )

    PASSWORD_SCHEMA_OBJ: PasswordValidator = PasswordValidator()
    PASSWORD_SCHEMA_OBJ \
        .min(8) \
        .max(100) \
        .has().uppercase() \
        .has().lowercase() \
        .has().digits() \
        .has().no().spaces() \

    # Token lifetimes in minutes: 4 hours and 30 days.
    ACCESS_TOKEN_EXPIRATION_TIME: int = 240
    REFRESH_TOKEN_EXPIRATION_TIME: int = 43200
    JWT_KEY: str

    # Thresholds:
    RAIN_THRESHOLD_MM: float = 5
    FIELD_CAPACITY_WINDOW_HOURS: int = 24
    STRESS_THRESHOLD_FRACTION: float = 0.5
    # With a soil type: the share of the water between field capacity and wilting point that plants can use
    # before they are stressed (FAO-56's depletion fraction p; 0.5 is commonly used for many crops).
    SOIL_TYPE_DEPLETION_FRACTION: float = 0.5
    LOW_DOSE_THRESHOLD_MM: float = 5.0
    HIGH_DOSE_THRESHOLD_MM: float = 5.0
    RAIN_ZERO_TOLERANCE: float = 0.1
    RAIN_GAP_TOLERANCE_HOURS: int = 3

    SM_IRRIGATION_JUMP_PCT: float = 3.0
    SM_GAUGE_BLACKOUT_DAYS: int = 2

    # Weights
    GLOBAL_WEIGHTS: dict[int, float] = {
        10: 0.15,
        20: 0.20,
        30: 0.20,
        40: 0.15,
        50: 0.15,
        60: 0.15,
    }

    SERVICE_PORT: int = 8005
    JWT_ALGORITHM: str = "HS256"

    # Gatekeeper info
    USING_GATEKEEPER: bool = True
    GATEKEEPER_BASE_URL: Optional[str] = "http://gatekeeper:8001/"
    GATEKEEPER_USERNAME: Optional[str] = None
    GATEKEEPER_PASSWORD: Optional[str] = None
    SERVICE_NAME: str = "irrigation"

    # Outside services; the defaults are the public ones. Open-Meteo gives the ETo history and the weather the nightly
    # job calculates ETo from; OpenTopoData's EU-DEM 25 m data set confirms a new parcel is in Europe.
    OPEN_METEO_HISTORICAL_URL: str = "https://historical-forecast-api.open-meteo.com/v1/forecast"
    OPEN_METEO_FORECAST_URL: str = "https://api.open-meteo.com/v1/forecast"
    OPENTOPODATA_URL: str = "https://api.opentopodata.org/v1/eudem25m"


settings = Settings()
