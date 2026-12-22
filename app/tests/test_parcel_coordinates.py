"""
WKT lists each point as longitude then latitude. Parcel centres must come out as latitude = y and
longitude = x, wherever they are used: the locations Irrigation stores, the elevation check and the
weather lookups for Farm Calendar parcels.
"""
from unittest.mock import MagicMock
from api.deps import Account
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException

from schemas import NewLocationWKT
from utils.fcutils import fetch_parcel_lat_lon, wkt_centroid_lat_lon

# A small parcel near Athens, in Farm Calendar's (standard) order: longitude first.
ACCOUNT = Account(username="tester", token="token")

ATHENS_PARCEL = ("POLYGON ((23.7280 38.3090, 23.7300 38.3090, 23.7300 38.3110, "
                 "23.7280 38.3110, 23.7280 38.3090))")
ATHENS_LAT, ATHENS_LON = 38.3100, 23.7290


def test_wkt_centre_is_latitude_y_and_longitude_x():
    lat, lon = wkt_centroid_lat_lon(ATHENS_PARCEL)

    assert lat == pytest.approx(ATHENS_LAT)
    assert lon == pytest.approx(ATHENS_LON)


@pytest.mark.parametrize("text", ["", "   ", None, "POLYGON EMPTY"])
def test_wkt_centre_of_nothing_is_an_error(text):
    with pytest.raises(ValueError):
        wkt_centroid_lat_lon(text)


def test_farm_calendar_parcel_without_a_location_uses_its_boundary():
    parcel = {"location": {"lat": None, "long": None}, "hasGeometry": {"asWKT": ATHENS_PARCEL}}

    lat, lon = fetch_parcel_lat_lon(parcel)

    assert lat == pytest.approx(ATHENS_LAT)
    assert lon == pytest.approx(ATHENS_LON)


def test_farm_calendar_parcel_location_point_comes_first():
    parcel = {"location": {"lat": "38.30924716", "long": "23.72833467"}, "hasGeometry": {"asWKT": ATHENS_PARCEL}}

    assert fetch_parcel_lat_lon(parcel) == (38.30924716, 23.72833467)


@pytest.mark.parametrize("parcel", [
    {},
    {"location": None, "hasGeometry": None},
    {"location": {"lat": None, "long": None}, "hasGeometry": {"asWKT": None}},
])
def test_farm_calendar_parcel_without_location_or_boundary_is_a_400(parcel):
    with pytest.raises(HTTPException) as raised:
        fetch_parcel_lat_lon(parcel)

    assert raised.value.status_code == 400


def test_farm_calendar_parcel_with_unreadable_boundary_is_a_400():
    with pytest.raises(HTTPException) as raised:
        fetch_parcel_lat_lon({"location": {}, "hasGeometry": {"asWKT": "POLYGON ((1 2, oops))"}})

    assert raised.value.status_code == 400


# --- POST /api/v1/location/parcel-wkt/ --------------------------------------------------------------

def elevation_reply(elevation=120.0):
    reply = MagicMock(status_code=200)
    reply.json.return_value = {"results": [{"elevation": elevation}], "status": "OK"}
    return reply


@pytest.fixture
def location_endpoint(monkeypatch):
    from api.api_v1.endpoints import location as endpoint

    monkeypatch.setattr(endpoint.requests, "get", MagicMock(return_value=elevation_reply()))
    monkeypatch.setattr(endpoint, "location", MagicMock())  # the location CRUD
    return endpoint


def test_parcel_location_is_stored_and_checked_latitude_first(location_endpoint):
    location_endpoint.add_location_wkt(NewLocationWKT(coordinates=ATHENS_PARCEL), db=MagicMock(), account=ACCOUNT)

    url = location_endpoint.requests.get.call_args.kwargs["url"]
    queried_lat, queried_lon = map(float, parse_qs(urlparse(url).query)["locations"][0].split(","))
    assert queried_lat == pytest.approx(ATHENS_LAT)  # opentopodata takes "latitude,longitude"
    assert queried_lon == pytest.approx(ATHENS_LON)

    stored = location_endpoint.location.create.call_args.kwargs["obj_in"]
    assert stored.latitude == pytest.approx(ATHENS_LAT)
    assert stored.longitude == pytest.approx(ATHENS_LON)


def refused_boundary(endpoint, wkt_text) -> HTTPException:
    with pytest.raises(HTTPException) as raised:
        endpoint.add_location_wkt(NewLocationWKT(coordinates=wkt_text), db=MagicMock(), account=ACCOUNT)
    endpoint.requests.get.assert_not_called()  # refused before the elevation lookup
    endpoint.location.create.assert_not_called()
    return raised.value


def test_parcel_with_impossible_latitude_is_refused_without_a_lookup(location_endpoint):
    error = refused_boundary(location_endpoint, "POLYGON ((10 95, 11 95, 11 96, 10 96, 10 95))")

    assert error.status_code == 422
    assert "longitude first" in error.detail


@pytest.mark.parametrize("wkt_text", [
    # Centre on the globe, but some points off it: the old centre-only check let these through.
    "POLYGON ((170 10, 190 10, 190 20, 170 20, 170 10))",
    "POLYGON ((10 80, 20 80, 20 100, 10 100, 10 80))",
    "POLYGON ((-181 0, -179 0, -179 1, -181 1, -181 0))",
])
def test_parcel_with_a_point_off_the_globe_is_refused(location_endpoint, wkt_text):
    error = refused_boundary(location_endpoint, wkt_text)

    assert error.status_code == 422
    assert "longitude from -180 to 180 followed by a latitude from -90 to 90" in error.detail


@pytest.mark.parametrize("wkt_text, kind", [
    ("POINT (23.729 38.31)", "POINT"),
    ("LINESTRING (23.728 38.309, 23.730 38.311)", "LINESTRING"),
    ("MULTIPOINT ((23.728 38.309), (23.730 38.311))", "MULTIPOINT"),
    ("GEOMETRYCOLLECTION (" + ATHENS_PARCEL + ")", "GEOMETRYCOLLECTION"),
])
def test_parcel_that_is_not_a_polygon_is_refused(location_endpoint, wkt_text, kind):
    error = refused_boundary(location_endpoint, wkt_text)

    assert error.status_code == 422
    assert error.detail == "A parcel boundary must be a POLYGON or MULTIPOLYGON; this WKT is a {}.".format(kind)


@pytest.mark.parametrize("wkt_text", [
    # A bow tie: the edges cross in the middle.
    "POLYGON ((23.728 38.309, 23.730 38.311, 23.730 38.309, 23.728 38.311, 23.728 38.309))",
    # Two polygons that overlap.
    "MULTIPOLYGON (((0 0, 2 0, 2 2, 0 2, 0 0)), ((1 1, 3 1, 3 3, 1 3, 1 1)))",
])
def test_parcel_whose_edges_cross_is_refused(location_endpoint, wkt_text):
    error = refused_boundary(location_endpoint, wkt_text)

    assert error.status_code == 422
    assert error.detail.startswith("The boundary isn't a valid shape (")


@pytest.mark.parametrize("wkt_text", [
    "POLYGON ((0 0, nan 0, 1 1, 0 1, 0 0))",
    "POLYGON ((inf 0, 1 0, 1 1, 0 1, inf 0))",
])
def test_parcel_with_a_point_that_is_not_a_number_is_refused(location_endpoint, wkt_text):
    error = refused_boundary(location_endpoint, wkt_text)

    assert error.status_code == 422
    assert "NaN or infinite" in error.detail


@pytest.mark.parametrize("wkt_text", ["POLYGON ((1 2, oops))", "POLYGON ((0 0, 1 0, 1 1, 0 0", "", "POLYGON EMPTY"])
def test_unreadable_wkt_is_still_a_400(location_endpoint, wkt_text):
    error = refused_boundary(location_endpoint, wkt_text)

    assert error.status_code == 400


def test_multipolygon_parcel_is_stored_at_its_centre(location_endpoint):
    # Two separate squares east and west of 23.729, around latitude 38.310.
    parcel = ("MULTIPOLYGON (((23.727 38.309, 23.728 38.309, 23.728 38.311, 23.727 38.311, 23.727 38.309)),"
              " ((23.730 38.309, 23.731 38.309, 23.731 38.311, 23.730 38.311, 23.730 38.309)))")

    location_endpoint.add_location_wkt(NewLocationWKT(coordinates=parcel), db=MagicMock(), account=ACCOUNT)

    stored = location_endpoint.location.create.call_args.kwargs["obj_in"]
    assert stored.latitude == pytest.approx(38.310)
    assert stored.longitude == pytest.approx(23.729)


def test_the_example_boundaries_are_accepted(location_endpoint):
    # The example in the endpoint's description and the dashboard's example.wkt, and the one shown in the dashboard.
    for parcel in ("POLYGON ((21.2 40.2, 21.3 40.3, 25.2 40.5, 23.1 36.1, 21.2 40.2))",
                   "POLYGON ((30 10, 40 40, 20 40, 10 20, 30 10))"):
        location_endpoint.add_location_wkt(NewLocationWKT(coordinates=parcel), db=MagicMock(), account=ACCOUNT)

    assert location_endpoint.location.create.call_count == 2


def test_parcel_outside_europe_is_refused_with_a_hint_about_the_order(location_endpoint):
    location_endpoint.requests.get.return_value = elevation_reply(elevation=None)

    with pytest.raises(HTTPException) as raised:
        # The Athens parcel written latitude first lands in Saudi Arabia, outside the elevation data.
        location_endpoint.add_location_wkt(
            NewLocationWKT(coordinates="POLYGON ((38.309 23.728, 38.309 23.730, 38.311 23.730, 38.309 23.728))"),
            db=MagicMock(), account=ACCOUNT)

    assert raised.value.status_code == 400
    assert "longitude first" in raised.value.detail
    location_endpoint.location.create.assert_not_called()
