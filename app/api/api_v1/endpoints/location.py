"""Locations: points whose ETo is stored, each the centre of a parcel boundary given as WKT."""

from typing import Annotated, Optional

import numpy
import requests
from fastapi import APIRouter, Depends, HTTPException
from requests import RequestException
from shapely import errors, get_coordinates
from shapely.validation import explain_validity
from sqlalchemy.orm import Session

from api.deps import Account, get_account, get_jwt, get_db
from core.config import settings
from schemas import Message, LocationCreate, NewLocationWKT, LocationsDB, LocationDB
from crud import location
from utils import centroid_lat_lon, load_wkt_shape

router = APIRouter()


def parcel_boundary_problem(
    geometry
) -> Optional[str]:
    """Why a shape read from WKT can't be a parcel boundary, or None when it can.

    A boundary is a POLYGON or MULTIPOLYGON whose points are all numbers on the globe (longitude -180 to 180, then
    latitude -90 to 90) and whose edges don't cross.
    """
    if geometry.geom_type not in ("Polygon", "MultiPolygon"):
        return "A parcel boundary must be a POLYGON or MULTIPOLYGON; this WKT is a {}.".format(
            geometry.geom_type.upper())

    if not numpy.isfinite(get_coordinates(geometry)).all():
        return ("Every point must be two numbers, longitude then latitude; this boundary has a point that is NaN or"
                " infinite.")

    min_lon, min_lat, max_lon, max_lat = geometry.bounds
    if not (min_lon >= -180 and max_lon <= 180 and min_lat >= -90 and max_lat <= 90):
        return ("Every point must be a longitude from -180 to 180 followed by a latitude from -90 to 90;"
                " this boundary reaches longitude {} to {} and latitude {} to {}."
                " Check that each point is longitude first, then latitude.").format(min_lon, max_lon, min_lat, max_lat)

    if not geometry.is_valid:
        return ("The boundary isn't a valid shape ({}). Check that its edges don't cross each other"
                " and that no part is repeated.").format(explain_validity(geometry))

    return None


@router.post("/parcel-wkt/", response_model=Message, dependencies=[Depends(get_jwt)])
def add_location_wkt(
    location_information: NewLocationWKT,
    db: Annotated[Session, Depends(get_db)],
    account: Annotated[Account, Depends(get_account)]
) -> Message:
    """Add a new location based on parcel information (wkt format).

    Each point is longitude then latitude, as in standard WKT. An example of a parcel represented with wkt:
    POLYGON ((21.2 40.2, 21.3 40.3, 25.2 40.5, 23.1 36.1, 21.2 40.2))

    WKT that can't be read gets 400. A shape that isn't a POLYGON or MULTIPOLYGON, has a point off the
    globe (longitude -180..180, latitude -90..90) or has edges that cross gets 422.
    """
    try:
        geometry = load_wkt_shape(location_information.coordinates)
    except (errors.ShapelyError, ValueError) as se:
        raise HTTPException(
            status_code=400,
            detail="Error during WKT parsing, please check format, floats,"
                   " that it encompasses a closed structure. Specific exception information: [{}]".format(se)
        ) from se

    # Checked before the elevation lookup, so an impossible shape isn't reported as a lookup problem.
    problem = parcel_boundary_problem(geometry)
    if problem:
        raise HTTPException(status_code=422, detail=problem)

    c_latitude, c_longitude = centroid_lat_lon(geometry)

    # Check whether opentopo returns an elevation (opentopodata takes "latitude,longitude")
    try:
        response_otd = requests.get(
            url="{}?locations={},{}".format(settings.OPENTOPODATA_URL, c_latitude, c_longitude),
            timeout=30
        )
    except RequestException as error:
        raise HTTPException(
            status_code=400,
            detail="Error, can't check topographical location of wkt parcel, please try again later."
        ) from error

    if not 200 <= response_otd.status_code < 300:
        raise HTTPException(
            status_code=400,
            detail="Error, topographical api issue, please try again later."
        )

    body = response_otd.json()

    if "results" not in body:
        raise HTTPException(
            status_code=400,
            detail="Error, topographical api failed to return a result, please try again later."
        )

    if len(body["results"]) == 0:
        raise HTTPException(
            status_code=400,
            detail="Error, topographical api returned an empty results set, please try again later."
        )

    if "elevation" not in body["results"][0]:
        raise HTTPException(
            status_code=400,
            detail="Error, elevation data missing from topographical api call, please try again later."
        )

    if not body["results"][0]["elevation"]:
        raise HTTPException(
            status_code=400,
            detail="Error, wkt coordinates do not point to a European location, only European continental parcels "
                   "are supported currently. Check that each point is longitude first, then latitude."
        )

    created = location.create(db=db, obj_in=LocationCreate(latitude=float(c_latitude), longitude=float(c_longitude),
                                                           owner=account.username))
    if created is None:
        raise HTTPException(
            status_code=500,
            detail="A database error occurred; the location was not saved. Please try again."
        )

    return Message(message="Successfully created new location!")


@router.delete("/{location_id}/", response_model=Message, dependencies=[Depends(get_jwt)])
def remove_location(
    location_id: int,
    db: Annotated[Session, Depends(get_db)],
    account: Annotated[Account, Depends(get_account)]
):
    """Remove a location via ID (this also removes all recordings stored in database for this location).

    Only the account that added it, or a platform admin (403 otherwise).
    """
    location_db = location.get(db=db, id=location_id)

    if location_db is None:
        raise HTTPException(
            status_code=400,
            detail="Location with ID:{} does not exist.".format(location_id)
        )

    if not account.may_change(location_db.owner):
        raise HTTPException(
            status_code=403,
            detail="Only the account that added this location, or a platform admin, can delete it."
        )

    if location.remove(db=db, id=location_id) is None:
        raise HTTPException(
            status_code=500,
            detail="A database error occurred; the location was not deleted. Please try again."
        )

    return Message(
        message="Successfully deleted the location"
    )


@router.get("/{location_id}/", response_model=LocationDB, dependencies=[Depends(get_jwt)])
def get_location(
    location_id: int,
    db: Annotated[Session, Depends(get_db)]
):
    """View a location by ID."""
    location_db = location.get(db=db, id=location_id)

    if location_db is None:
        raise HTTPException(
            status_code=400,
            detail="Error, Location with ID:{} does not exist.".format(location_id)
        )

    return location_db


@router.get("/", response_model=LocationsDB, dependencies=[Depends(get_jwt)])
def get_all(
    db: Annotated[Session, Depends(get_db)]
):
    """Get all locations."""
    locations = location.get_all(db=db)

    return LocationsDB(locations=locations)
