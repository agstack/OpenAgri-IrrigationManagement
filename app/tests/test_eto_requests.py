"""
Crop water need (ETo): bad date ranges are refused with a 400 before anything is looked up, and a
weather service or Farm Calendar that fails, refuses or answers nonsense gives a clear 400 or 502,
never a 500.
"""
import datetime
from unittest.mock import MagicMock

import pytest
import requests
from fastapi import HTTPException

from api.api_v1.endpoints import eto as eto_endpoints
from utils import fcutils, wdutil

TODAY_UTC = datetime.datetime.now(datetime.timezone.utc).date()
ATHENS_PARCEL = {
    "location": {"lat": None, "long": None},
    "hasGeometry": {"asWKT": "POLYGON ((23.728 38.309, 23.730 38.309, 23.730 38.311, 23.728 38.311, 23.728 38.309))"},
}


def refused(call, *args, **kwargs) -> HTTPException:
    with pytest.raises(HTTPException) as raised:
        call(*args, **kwargs)
    return raised.value


# --- date ranges ------------------------------------------------------------------------------------

def test_from_after_to_is_refused_with_the_right_wording():
    error = refused(eto_endpoints._check_weather_period, datetime.date(2024, 5, 2), datetime.date(2024, 5, 1))

    assert error.status_code == 400
    assert error.detail == "from_date (2024-05-02) can't be later than to_date (2024-05-01)."


def test_a_future_to_date_is_refused():
    to_date = TODAY_UTC + datetime.timedelta(days=3)

    error = refused(eto_endpoints._check_weather_period, TODAY_UTC, to_date)

    assert error.status_code == 400
    assert "in the future" in error.detail


def test_today_is_allowed_in_every_time_zone():
    today_in_utc_plus_14 = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date()

    eto_endpoints._check_weather_period(TODAY_UTC - datetime.timedelta(days=14), TODAY_UTC)
    eto_endpoints._check_weather_period(today_in_utc_plus_14, today_in_utc_plus_14)
    error = refused(eto_endpoints._check_weather_period, today_in_utc_plus_14,
                    today_in_utc_plus_14 + datetime.timedelta(days=1))
    assert error.status_code == 400


def test_a_period_of_366_days_is_allowed_but_not_367():
    start = datetime.date(2024, 1, 1)
    eto_endpoints._check_weather_period(start, datetime.date(2024, 12, 31))  # 366 days, a leap year

    error = refused(eto_endpoints._check_weather_period, start, datetime.date(2025, 1, 1))

    assert error.status_code == 400
    assert "367 days" in error.detail and "at most 366 days" in error.detail


def calculate_gk(from_date, to_date):
    return eto_endpoints.calculate_eto_via_gk(
        parcel_id="parcel-1", from_date=from_date, to_date=to_date, access_token="token",
        crop=None, stage=None, formatting="JSON")


def test_crop_water_need_refuses_bad_dates_before_looking_anything_up(monkeypatch):
    lookup = MagicMock()
    monkeypatch.setattr(eto_endpoints, "fetch_parcel_by_id", lookup)
    monkeypatch.setattr(eto_endpoints, "fetch_weather_data", lookup)

    error = refused(calculate_gk, TODAY_UTC - datetime.timedelta(days=400), TODAY_UTC)

    assert error.status_code == 400
    lookup.assert_not_called()


# --- crop water need, end to end with the outside calls replaced ------------------------------------

def test_crop_water_need_looks_weather_up_at_the_parcel_latitude_and_longitude(monkeypatch):
    weather = MagicMock(return_value={"data": [
        {"date": "2024-09-20", "values": {"et0_fao_evapotranspiration": 4.2}},
        {"date": "2024-09-21", "values": {}},
    ]})
    monkeypatch.setattr(eto_endpoints, "fetch_parcel_by_id", MagicMock(return_value=ATHENS_PARCEL))
    monkeypatch.setattr(eto_endpoints, "fetch_weather_data", weather)

    result = calculate_gk(datetime.date(2024, 9, 20), datetime.date(2024, 9, 21))

    assert weather.call_args.kwargs["latitude"] == pytest.approx(38.31)
    assert weather.call_args.kwargs["longitude"] == pytest.approx(23.729)
    assert [(c.date, c.value) for c in result.calculations] == [
        (datetime.date(2024, 9, 20), 4.2), (datetime.date(2024, 9, 21), None)]


def test_crop_water_need_with_unreadable_weather_figures_is_a_502(monkeypatch):
    monkeypatch.setattr(eto_endpoints, "fetch_parcel_by_id", MagicMock(return_value=ATHENS_PARCEL))
    monkeypatch.setattr(eto_endpoints, "fetch_weather_data", MagicMock(return_value={"data": [
        {"date": "not a date", "values": {"et0_fao_evapotranspiration": 4.2}}]}))

    error = refused(calculate_gk, datetime.date(2024, 9, 20), datetime.date(2024, 9, 21))

    assert error.status_code == 502


# --- replies from the weather service ---------------------------------------------------------------

class Reply:
    def __init__(self, status_code, body=None, json_error=False):
        self.status_code = status_code
        self._body = body
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body


def fetch_weather_with_reply(monkeypatch, reply=None, raises=None):
    post = MagicMock(return_value=reply, side_effect=raises)
    monkeypatch.setattr(wdutil.requests, "post", post)
    return wdutil.fetch_weather_data(
        latitude=38.31, longitude=23.73, start_date=datetime.date(2024, 9, 20), end_date=datetime.date(2024, 9, 21),
        variables=["et0_fao_evapotranspiration"], access_token="token")


def test_weather_reply_is_returned_when_it_is_readable(monkeypatch):
    body = {"location": {"lat": 38.31, "lon": 23.73}, "source": "openmeteo",
            "data": [{"date": "2024-09-20", "values": {"et0_fao_evapotranspiration": 4.2}}]}

    assert fetch_weather_with_reply(monkeypatch, Reply(200, body)) == body
    sent = wdutil.requests.post.call_args.kwargs["json"]
    assert (sent["lat"], sent["lon"]) == (38.31, 23.73)


@pytest.mark.parametrize("reply, status, words", [
    (Reply(400, {"detail": "Open-Meteo refused the request: end_date is out of range"}), 400, "out of range"),
    (Reply(422, {"detail": [{"loc": ["body", "start"], "msg": "Input should be a valid date"}]}), 400, "valid date"),
    (Reply(401, {"detail": "Not authenticated"}), 400, "HTTP 401"),
    (Reply(403, json_error=True), 400, "HTTP 403"),
    (Reply(404, {"detail": "Not Found"}), 502, "HTTP 404"),
    (Reply(429, {"detail": "Too many requests"}), 502, "HTTP 429"),
    (Reply(500, json_error=True), 502, "HTTP 500"),
    (Reply(502, {"detail": "Open-Meteo is not available right now (HTTP 503)."}), 502, "HTTP 502"),
    (Reply(503, json_error=True), 502, "HTTP 503"),
    (Reply(200, json_error=True), 502, "couldn't be read"),
    (Reply(200, ["not", "a", "dict"]), 502, "couldn't be read"),
    (Reply(200, {"detail": "no data key"}), 502, "couldn't be read"),
    (Reply(200, {"data": [{"date": "2024-09-20", "values": None}]}), 502, "couldn't be read"),
])
def test_weather_failures_become_a_400_or_502(monkeypatch, reply, status, words):
    error = refused(fetch_weather_with_reply, monkeypatch, reply)

    assert error.status_code == status
    assert words in error.detail


def test_weather_service_out_of_reach_is_a_502(monkeypatch):
    error = refused(fetch_weather_with_reply, monkeypatch, raises=requests.ConnectionError("refused"))

    assert error.status_code == 502


def test_a_long_weather_error_is_shortened(monkeypatch):
    error = refused(fetch_weather_with_reply, monkeypatch, Reply(400, {"detail": "x" * 1000}))

    assert error.status_code == 400
    assert len(error.detail) < 300


# --- replies from Farm Calendar ---------------------------------------------------------------------

def fetch_parcel_with_reply(monkeypatch, reply=None, raises=None):
    monkeypatch.setattr(fcutils.requests, "get", MagicMock(return_value=reply, side_effect=raises))
    return fcutils.fetch_parcel_by_id(access_token="token", parcel_id="parcel-1")


def test_unknown_parcel_is_none(monkeypatch):
    assert fetch_parcel_with_reply(monkeypatch, Reply(404, {"detail": "Not found."})) is None


@pytest.mark.parametrize("reply, status", [
    (Reply(403, {"detail": "You do not have permission."}), 400),
    (Reply(500, json_error=True), 502),
    (Reply(200, json_error=True), 502),
    (Reply(200, ["not", "a", "parcel"]), 502),
])
def test_farm_calendar_failures_become_a_400_or_502(monkeypatch, reply, status):
    assert refused(fetch_parcel_with_reply, monkeypatch, reply).status_code == status


def test_farm_calendar_out_of_reach_is_a_502(monkeypatch):
    error = refused(fetch_parcel_with_reply, monkeypatch, raises=requests.ConnectionError("refused"))

    assert error.status_code == 502


# --- the crop's coefficient (Kc) ----------------------------------------------------------------------

CROP_ID = "0b1d6c2e-5a4f-4c1e-9a43-0d6f2f0c9a11"


def test_crop_kc_is_read_from_farm_calendar(monkeypatch):
    monkeypatch.setattr(eto_endpoints.deps, "is_using_gatekeeper", lambda: None)
    monkeypatch.setattr(eto_endpoints, "fetch_farm_crop_by_id", MagicMock(return_value={"kc_mid": "1.15"}))

    assert eto_endpoints._resolve_kc_value("token", CROP_ID, eto_endpoints.KcStage.kc_mid) == pytest.approx(1.15)


def test_farm_calendar_out_of_reach_is_a_503_not_plain_eto(monkeypatch):
    # Plain ETo labelled as the crop's water use would mislead; say what's wrong instead.
    monkeypatch.setattr(eto_endpoints.deps, "is_using_gatekeeper", lambda: None)
    monkeypatch.setattr(eto_endpoints, "fetch_farm_crop_by_id", MagicMock(side_effect=fcutils.FarmCalendarUnavailable()))

    error = refused(eto_endpoints._resolve_kc_value, "token", CROP_ID, eto_endpoints.KcStage.kc_mid)

    assert error.status_code == 503
    assert "Farm Calendar can't be reached" in error.detail and "choose no crop" in error.detail


def test_no_crop_chosen_needs_no_farm_calendar(monkeypatch):
    lookup = MagicMock()
    monkeypatch.setattr(eto_endpoints, "fetch_farm_crop_by_id", lookup)

    assert eto_endpoints._resolve_kc_value("token", None, None) is None
    lookup.assert_not_called()
