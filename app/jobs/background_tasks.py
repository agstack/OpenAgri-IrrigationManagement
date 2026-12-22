"""The nightly job that calculates and stores today's ETo for every location from Open-Meteo's weather."""

import datetime
import logging
import math
import time

import pandas as pd
import requests
from eto import ETo
from requests import RequestException

import db.session
from core.config import settings
from crud import eto
from models import Location
from schemas import EToInputData, EtoCreate

logger = logging.getLogger(__name__)

# The daily weather the ETo calculation needs, yesterday's and today's ([1] is today, in the location's time zone).
FORECAST_DAILY_VARIABLES = (
    "temperature_2m_max,temperature_2m_mean,relative_humidity_2m_mean,pressure_msl_mean,surface_pressure_mean,"
    "wind_speed_10m_mean,temperature_2m_min"
)

# Open-Meteo sometimes refuses for a moment (busy or rate-limited) or doesn't answer; such a location is asked
# again after a pause, up to FORECAST_ATTEMPTS times in all.
FORECAST_ATTEMPTS = 3
FORECAST_RETRY_PAUSE_SECONDS = 10
BUSY_STATUSES = {429, 500, 502, 503, 504}


def get_weather_data():
    """Stores today's ETo for every location; a location whose weather fails is logged and skipped."""
    session = db.session.SessionLocal()
    try:
        _store_todays_eto(session)
    finally:
        session.close()


def _fetch_forecast(location):
    """Open-Meteo's answer for a location, or None (with the reason logged) when it can't be had.

    A refusal because Open-Meteo is busy, or no answer at all, is tried again after a pause; any other refusal is
    final at once.
    """
    url = "{}?latitude={}&longitude={}&daily={}&timezone=auto&past_days=1&forecast_days=1".format(
        settings.OPEN_METEO_FORECAST_URL, location.latitude, location.longitude, FORECAST_DAILY_VARIABLES)
    for attempt in range(1, FORECAST_ATTEMPTS + 1):
        try:
            response = requests.get(url=url, timeout=120)
        except RequestException:
            if attempt == FORECAST_ATTEMPTS:
                logger.warning("Couldn't reach Open-Meteo for location %s (attempt %s of %s); no ETo for it today.",
                               location.id, attempt, FORECAST_ATTEMPTS, exc_info=True)
                return None
        else:
            if 200 <= response.status_code < 300:
                return response
            if response.status_code not in BUSY_STATUSES or attempt == FORECAST_ATTEMPTS:
                logger.warning("Open-Meteo answered HTTP %s for location %s (attempt %s of %s); no ETo for it today.",
                               response.status_code, location.id, attempt, FORECAST_ATTEMPTS)
                return None
        time.sleep(FORECAST_RETRY_PAUSE_SECONDS)
    return None


def _store_todays_eto(session):
    locations = session.query(Location).all()

    if len(locations) == 0:
        return

    weather_info = []
    for location in locations:
        response = _fetch_forecast(location)
        if response is None:
            continue

        body = response.json()

        # Attempt to extract information. The day is Open-Meteo's (the location's own calendar day): at
        # 22:07 server time it is already tomorrow east of UTC+1, so the server's date would be a day off.
        try:
            day = datetime.date.fromisoformat(body["daily"]["time"][1])
            weather = EToInputData(
                t_min=body["daily"]["temperature_2m_min"][1],
                t_max=body["daily"]["temperature_2m_max"][1],
                t_mean=body["daily"]["temperature_2m_mean"][1],
                rh_mean=body["daily"]["relative_humidity_2m_mean"][1],
                u_z=body["daily"]["wind_speed_10m_mean"][1],
                p=body["daily"]["surface_pressure_mean"][1] / 10,
                sea_level=int(body["daily"]["pressure_msl_mean"][1])
            )
        except Exception:
            logger.warning("Open-Meteo's weather for location %s couldn't be read; no ETo for it today.",
                           location.id, exc_info=True)
            continue

        weather_info.append((weather, location.latitude, location.longitude, location.id, body["elevation"], day))

    eto_calculations = []

    for wi in weather_info:
        df_dict = {
            "T_min": [wi[0].t_min],
            "T_max": [wi[0].t_max],
            "T_mean": [wi[0].t_mean],
            "RH_mean": [wi[0].rh_mean],
            "U_z": [wi[0].u_z],
            "P": [wi[0].p]
        }
        df = pd.DataFrame(data=df_dict, index=[pd.Timestamp(wi[5])])

        eto_obj = ETo(df=df, lat=wi[1], lon=wi[2], freq="D", z_msl=wi[4], z_u=10)

        eto_calculations.append((wi, eto_obj.eto_fao()))

    to_store = []
    for wi, result in eto_calculations:
        value = float(result.iloc[0])
        if not math.isfinite(value):
            logger.warning("The weather of location %s gave no ETo value for %s; nothing stored for it.", wi[3], wi[5])
            continue
        to_store.append(EtoCreate(date=wi[5], value=value, location_id=wi[3]))

    stored = eto.batch_create(db=session, obj_in=to_store)
    if stored is not None:
        logger.info("Stored today's ETo for %s of %s locations.", len(stored), len(locations))
