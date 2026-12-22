"""Reference evapotranspiration (ETo): stored per location, or looked up for a parcel or coordinates.

Optionally multiplied by a crop's coefficient (Kc) at a growth stage.
"""

import datetime
import uuid

from typing import Annotated, Literal, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from api import deps
import crud
from api.deps import get_jwt

from schemas import EToResponse, Calculation, KcStage
from utils import (
    FarmCalendarUnavailable,
    fetch_farm_crop_by_id,
    fetch_historical_eto_for_location,
    fetch_parcel_by_id,
    fetch_parcel_lat_lon,
    fetch_weather_data,
    jsonld_eto_response,
    select_kc_field,
)

router = APIRouter()

# Longest period (in days, both ends included) weather is looked up for in one request: a leap year.
MAX_PERIOD_DAYS = 366


def _latest_date_anywhere() -> datetime.date:
    """Today's date in the time zone furthest ahead (UTC+14).

    Used as "today" so that no caller's own today is refused as a future date, whatever their time zone.
    """
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date()


def _check_date_order(from_date: datetime.date, to_date: datetime.date) -> None:
    if from_date > to_date:
        raise HTTPException(
            status_code=400,
            detail="from_date ({}) can't be later than to_date ({}).".format(from_date, to_date)
        )


def _check_weather_period(from_date: datetime.date, to_date: datetime.date) -> None:
    """A period weather can be looked up for: in order, not in the future, at most MAX_PERIOD_DAYS long."""
    _check_date_order(from_date, to_date)

    if to_date > _latest_date_anywhere():
        raise HTTPException(
            status_code=400,
            detail="to_date ({}) is in the future; weather is only available up to today.".format(to_date)
        )

    days = (to_date - from_date).days + 1
    if days > MAX_PERIOD_DAYS:
        raise HTTPException(
            status_code=400,
            detail="The period from {} to {} is {} days long; it can be at most {} days.".format(
                from_date, to_date, days, MAX_PERIOD_DAYS)
        )


def _calculations_from_weather(weather_data: dict) -> List[Calculation]:
    """ETo per day from a weather service reply (see fetch_weather_data)."""
    try:
        return [
            Calculation(date=wd["date"], value=wd["values"].get("et0_fao_evapotranspiration"))
            for wd in weather_data["data"]
        ]
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        # ValueError includes pydantic's ValidationError (e.g. a date or value that isn't one)
        raise HTTPException(
            status_code=502,
            detail="The weather service sent ETo figures that couldn't be read."
        ) from error


def _apply_kc(calculations: List[Calculation], kc_value: Optional[float]) -> None:
    if kc_value is None:
        return

    for c in calculations:
        if c.value is not None:
            c.value = c.value * kc_value


def _resolve_kc_value(access_token: str, crop: Optional[uuid.UUID], stage: Optional[KcStage]) -> Optional[float]:
    if not crop or not stage:
        return None

    # Not a transient outage - this deployment has no FarmCalendar integration at all
    deps.is_using_gatekeeper()

    try:
        farm_crop = fetch_farm_crop_by_id(access_token=access_token, crop_id=str(crop))
    except FarmCalendarUnavailable as error:
        # Without the crop's Kc this can't be the crop's water use; plain ETo under that label would mislead.
        raise HTTPException(
            status_code=503,
            detail="Farm Calendar can't be reached, so the crop's coefficient (Kc) is unknown. "
                   "Try again in a moment, or choose no crop to see ETo."
        ) from error

    if farm_crop is None:
        raise HTTPException(404, f"No crop found in FarmCalendar with id {crop}")

    kc_value = select_kc_field(farm_crop, stage)
    if kc_value is None:
        raise HTTPException(404, f"No KC coefficient set for crop {crop}, stage {stage}")

    return kc_value


@router.get("/get-calculations/{location_id}/from/{from_date}/to/{to_date}/", dependencies=[Depends(get_jwt)])
def get_calculations(
    location_id: int,
    from_date: datetime.date,
    to_date: datetime.date,
    db: Annotated[Session, Depends(deps.get_db)],
    access_token: Annotated[str, Depends(get_jwt)],
    crop: Optional[uuid.UUID] = None,
    stage: Optional[KcStage] = None,
    formatting: Literal["JSON", "JSON-LD"] = "JSON"
):
    """Returns ETo calculations for the requested days."""
    _check_date_order(from_date, to_date)

    location_db = crud.location.get(db=db, id=location_id)

    if location_db is None:
        raise HTTPException(
            status_code=400,
            detail="Error, location with ID:{} does not exist.".format(location_id)
        )

    kc_value = _resolve_kc_value(access_token=access_token, crop=crop, stage=stage)

    eto_response = EToResponse(
            calculations=crud.eto.get_calculations(
                db=db,
                from_date=from_date,
                to_date=to_date,
                location_id=location_id
            )
        )

    _apply_kc(eto_response.calculations, kc_value)

    if formatting.lower() == "json":
        return eto_response
    return jsonld_eto_response(eto_response)


@router.get("/calculate-gk/")
def calculate_eto_via_gk(
        parcel_id: str,
        from_date: datetime.date,
        to_date: datetime.date,
        access_token: Annotated[str, Depends(get_jwt)],
        crop: Optional[uuid.UUID] = None,
        stage: Optional[KcStage] = None,
        formatting: Literal["JSON", "JSON-LD"] = "JSON"
):
    """Returns requested ETo calculations based on FC farm parcel and date interval.

    At most 366 days, up to today.
    """
    _check_weather_period(from_date, to_date)

    parcel_fc = fetch_parcel_by_id(access_token=access_token, parcel_id=parcel_id)

    if not parcel_fc:
        raise HTTPException(
            status_code=400,
            detail="Parcel with ID:{} doesn't exist".format(parcel_id)
        )

    lat, lon = fetch_parcel_lat_lon(parcel_fc)

    weather_data = fetch_weather_data(
        latitude=lat, longitude=lon, access_token=access_token, start_date=from_date, end_date=to_date,
        variables=["et0_fao_evapotranspiration"]
    )

    kc_value = _resolve_kc_value(access_token=access_token, crop=crop, stage=stage)

    response_json = EToResponse(calculations=_calculations_from_weather(weather_data))

    _apply_kc(response_json.calculations, kc_value)

    if formatting.lower() == "json":
        return response_json
    return jsonld_eto_response(response_json)


@router.get("/calculate-coordinates/", dependencies=[Depends(get_jwt)])
def calculate_eto_by_coordinates(
        latitude: float,
        longitude: float,
        from_date: datetime.date,
        to_date: datetime.date,
        access_token: Annotated[str, Depends(get_jwt)],
        crop: Optional[uuid.UUID] = None,
        stage: Optional[KcStage] = None,
        formatting: Literal["JSON", "JSON-LD"] = "JSON"
):
    """Returns ETo calculations for specific coordinates on demand (at most 366 days, up to today)."""
    _check_weather_period(from_date, to_date)

    weather_data = fetch_weather_data(
        latitude=latitude,
        longitude=longitude,
        access_token=access_token,
        start_date=from_date,
        end_date=to_date,
        variables=["et0_fao_evapotranspiration"]
    )

    kc_value = _resolve_kc_value(access_token=access_token, crop=crop, stage=stage)

    calculations = _calculations_from_weather(weather_data)
    _apply_kc(calculations, kc_value)

    response_obj = EToResponse(calculations=calculations)

    if formatting.lower() == "json":
        return response_obj
    return jsonld_eto_response(response_obj)


@router.get("/fetch-and-store-eto/")
def fetch_and_store_eto(
    location_id: int,
    from_date: datetime.date,
    to_date: datetime.date,
    db: Annotated[Session, Depends(deps.get_db)],
    access_token: Annotated[str, Depends(get_jwt)],
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    crop: Optional[uuid.UUID] = None,
    stage: Optional[KcStage] = None,
    formatting: Literal["JSON", "JSON-LD"] = "JSON"
):
    """Returns a location's ETo for the requested days, fetching the days not stored yet from Open-Meteo.

    The weather is that of the stored location's own coordinates; `latitude` and `longitude` are accepted
    for older callers and ignored. The fetched days are stored for the next request. At most 366 days,
    up to today. 404 for a location that doesn't exist.
    """
    _check_weather_period(from_date, to_date)

    location_db = crud.location.get(db=db, id=location_id)
    if location_db is None:
        raise HTTPException(status_code=404, detail="Location with ID:{} does not exist.".format(location_id))

    kc_value = _resolve_kc_value(access_token=access_token, crop=crop, stage=stage)

    response_json = fetch_historical_eto_for_location(
        location_id=location_id,
        latitude=location_db.latitude,
        longitude=location_db.longitude,
        from_date=from_date,
        to_date=to_date,
        db=db,
        kc_value=kc_value
    )

    if response_json is None:
        raise HTTPException(
            status_code=500,
            detail="Failed to fetch data from Open-Meteo or save to the database."
        )

    if formatting.lower() == "json":
        return response_json
    return jsonld_eto_response(response_json)
