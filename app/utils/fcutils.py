"""Farm Calendar, through GateKeeper: parcels and crops, and the centres of parcel boundaries."""

from typing import Optional, Tuple

import requests
from fastapi import HTTPException
from requests import RequestException
from shapely import wkt, errors

from core import settings
from schemas import KcStage


class FarmCalendarUnavailable(Exception):
    """Raised when FarmCalendar can't be reached at all (network/proxy failure)."""
    pass


def fetch_farm_crop_by_id(
        access_token: str,
        crop_id: str
):
    """A Farm Calendar crop, or None when there is none with this id.

    Raises FarmCalendarUnavailable when Farm Calendar can't be reached or fails, and refuses with Farm Calendar's
    own status when it refuses the request.
    """
    try:
        response_json = requests.get(
            url=str(settings.GATEKEEPER_BASE_URL).strip("/")
                + "/api/proxy/farmcalendar/api/v1/FarmCrops/{}/?format=json".format(crop_id),
            headers={"Content-Type": "application/json", "Authorization": "Bearer {}".format(access_token)},
            timeout=30
        )
    except RequestException as error:
        raise FarmCalendarUnavailable() from error

    if response_json.status_code == 404:
        return None

    if response_json.status_code >= 500:
        raise FarmCalendarUnavailable()

    if not response_json.ok:
        raise HTTPException(
            status_code=response_json.status_code,
            detail="Error fetching crop from FarmCalendar: {}".format(response_json.text[:200])
        )

    return response_json.json()


def select_kc_field(
        farm_crop: dict,
        stage: KcStage
) -> Optional[float]:
    """The crop's coefficient (Kc) at a growth stage, or None when it isn't set."""
    if stage == KcStage.kc_init:
        raw_value = farm_crop.get("kc_init")
    elif stage == KcStage.kc_mid:
        raw_value = farm_crop.get("kc_mid")
    elif stage == KcStage.kc_end:
        raw_value = farm_crop.get("kc_end")
    else:
        return None

    if raw_value is None:
        return None

    # DRF's DecimalField serializes as a string (e.g. "0.75") by default
    return float(raw_value)


def fetch_parcel_by_id(
        access_token: str,
        parcel_id: str
):
    """A Farm Calendar parcel, or None when there is none with this id.

    A parcel that can't be fetched or read is refused with 502 (Farm Calendar's fault) or 400 (refused).
    """
    try:
        response_json = requests.get(
            url=str(settings.GATEKEEPER_BASE_URL).strip("/")
                + "/api/proxy/farmcalendar/api/v1/FarmParcels/{}/?format=json".format(parcel_id),
            headers={"Content-Type": "application/json", "Authorization": "Bearer {}".format(access_token)},
            timeout=30
        )
    except RequestException as error:
        raise HTTPException(
            status_code=502,
            detail="Couldn't reach Farm Calendar to look up the parcel. Please try again later."
        ) from error

    if response_json.status_code == 404:
        return None

    if response_json.status_code >= 500:
        raise HTTPException(
            status_code=502,
            detail="Farm Calendar isn't available right now (HTTP {}). Please try again later.".format(
                response_json.status_code)
        )

    if not 200 <= response_json.status_code < 300:
        raise HTTPException(
            status_code=400,
            detail="Farm Calendar refused to return parcel {} (HTTP {}).".format(parcel_id, response_json.status_code)
        )

    try:
        parcel = response_json.json()
    except ValueError:
        parcel = None

    if not isinstance(parcel, dict):
        raise HTTPException(
            status_code=502,
            detail="Farm Calendar sent a parcel that couldn't be read."
        )

    return parcel


def load_wkt_shape(
        wkt_text: str
):
    """The shape a WKT text describes.

    Raises shapely's errors, or ValueError for missing or empty input.
    """
    if not isinstance(wkt_text, str) or not wkt_text.strip():
        raise ValueError("No WKT was given.")

    geometry = wkt.loads(wkt_text)
    if geometry is None or geometry.is_empty:
        raise ValueError("The WKT shape is empty.")

    return geometry


def centroid_lat_lon(
        geometry
) -> Tuple[float, float]:
    """(latitude, longitude) of the centre of a shape read from WKT.

    WKT writes each point as "x y", which for geographic coordinates means longitude first, then
    latitude: "POLYGON ((23.7283 38.3092, ...))" lies near Athens, at latitude 38.3 and longitude 23.7.
    Farm Calendar stores parcel boundaries this way and the dashboard asks for them this way.
    """
    centroid = geometry.centroid
    return float(centroid.y), float(centroid.x)


def wkt_centroid_lat_lon(
        wkt_text: str
) -> Tuple[float, float]:
    """(latitude, longitude) of the centre of a WKT shape; see centroid_lat_lon().

    Raises shapely's errors, or ValueError for missing or empty input.
    """
    return centroid_lat_lon(load_wkt_shape(wkt_text))


def fetch_parcel_lat_lon(
        parcel: dict
) -> Tuple[float, float]:
    """(latitude, longitude) of a Farm Calendar parcel: its location point, else the centre of its boundary."""
    # Use the parcel's own location point when it has one
    location = parcel.get("location") or {}
    try:
        lat, lon = float(location.get("lat")), float(location.get("long"))
    except (TypeError, ValueError):
        lat, lon = None, None

    if lat and lon:
        return lat, lon

    # Otherwise use the centre of the parcel's boundary
    wkt_polygon = (parcel.get("hasGeometry") or {}).get("asWKT")
    if not wkt_polygon:
        raise HTTPException(
            status_code=400,
            detail="The parcel has no location or boundary in Farm Calendar, so its weather can't be looked up."
        )

    try:
        return wkt_centroid_lat_lon(wkt_polygon)
    except (errors.ShapelyError, ValueError) as se:
        raise HTTPException(
            status_code=400,
            detail="Error during WKT parsing, provided WKT format has issues: {}".format(se)
        ) from se
