"""The weather service, through GateKeeper: weather history for a point."""

import datetime

import requests
from fastapi import HTTPException
from requests import RequestException

from core import settings
from enum import Enum

WEATHER_DATA_API_CALL_URL = str(settings.GATEKEEPER_BASE_URL).strip("/") + "/api/proxy/weather_data"

# The weather service may have to fetch a long period from Open-Meteo first.
WEATHER_DATA_TIMEOUT_SECONDS = 120

# 4xx replies that aren't about the request itself: the weather service is missing behind GateKeeper,
# timed out or is rate-limited. Like 5xx replies, they become a 502.
_NOT_CALLERS_FAULT = {404, 408, 429}

class TimeUnit(Enum):
    """Whether the weather history is per hour or per day."""
    HOURLY = "hourly"
    DAILY = "daily"


def _weather_error_detail(response: requests.Response) -> str:
    """The weather service's own explanation of an error ({"detail": ...}), kept short."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None

    if isinstance(detail, list):
        # Request validation errors: a list of {"loc": ..., "msg": ...}
        detail = "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail[:3])

    if not detail:
        return "HTTP {}".format(response.status_code)

    detail = " ".join(str(detail).split())
    return detail if len(detail) <= 200 else detail[:199] + "…"


def fetch_weather_data(
        latitude: float,
        longitude: float,
        start_date: datetime.date,
        end_date: datetime.date,
        variables: list,
        access_token: str,
        radius_km: int = 10,
        how_often: TimeUnit = TimeUnit.DAILY
) -> dict:
    """Weather history for a point, from the weather service (via GateKeeper).

    Returns the reply as a dict whose "data" is a list of {"date" or "timestamp": ..., "values": {...}}.
    Never lets a failure through as a 500: a request the weather service refuses (a 4xx about the
    request) becomes a 400 with its reason; anything else that isn't a readable 2xx reply becomes a 502.
    """
    try:
        response = requests.post(
            url=WEATHER_DATA_API_CALL_URL + "/api/v1/history/{}/".format(how_often.value),
            headers={"Content-Type": "application/json", "Authorization": "Bearer {}".format(access_token)},
            json={
                "lat": latitude,
                "lon": longitude,
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
                "variables": variables,
                "radius_km": radius_km
            },
            timeout=WEATHER_DATA_TIMEOUT_SECONDS
        )
    except RequestException as error:
        raise HTTPException(
            status_code=502,
            detail="Couldn't reach the weather service. Please try again later."
        ) from error

    status = response.status_code
    if 400 <= status < 500 and status not in _NOT_CALLERS_FAULT:
        raise HTTPException(
            status_code=400,
            detail="The weather service refused the request (HTTP {}): {}".format(
                status, _weather_error_detail(response))
        )

    if not 200 <= status < 300:
        raise HTTPException(
            status_code=502,
            detail="The weather service isn't available right now (HTTP {}). Please try again later.".format(status)
        )

    try:
        body = response.json()
    except ValueError:
        body = None

    readable = (
        isinstance(body, dict)
        and isinstance(body.get("data"), list)
        and all(isinstance(item, dict) and isinstance(item.get("values"), dict) for item in body["data"])
    )
    if not readable:
        raise HTTPException(
            status_code=502,
            detail="The weather service sent a reply that couldn't be read."
        )

    return body
