"""
The nightly job that stores today's reference evapotranspiration (ETo) for every location, and the ETo history
fetched from Open-Meteo on request.

The job asks Open-Meteo for each location's weather and calculates ETo with the ETo library (FAO-56). When
Open-Meteo is busy or doesn't answer, the location is asked again after a pause (three times in all). A location
whose weather still can't be fetched, or can't be read, is skipped and logged; the others are still stored. The ETo calculation
itself runs for real here: with ETo 1.1.0 it failed on numpy 2.4 and later, so the job stored nothing.

Runs against an in-memory SQLite database; Open-Meteo is replaced by a fake.
"""
import datetime
import logging
from unittest import mock

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.config import settings
from db.base_class import Base
from jobs import background_tasks
from models import Eto, Location
from utils import omutils

TODAY_WEATHER = {
    "time": ["2026-06-14", "2026-06-15"],
    "temperature_2m_max": [20.0, 24.0], "temperature_2m_mean": [15.0, 18.0], "relative_humidity_2m_mean": [60.0, 55.0],
    "pressure_msl_mean": [1013.0, 1012.0], "surface_pressure_mean": [1000.0, 999.0],
    "wind_speed_10m_mean": [3.0, 4.0], "temperature_2m_min": [10.0, 12.0],
}


class Reply:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


@pytest.fixture
def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autocommit=False, autoflush=False)
    engine.dispose()


def add_locations(make_session, *points):
    with make_session() as session:
        rows = [Location(latitude=lat, longitude=lon) for lat, lon in points]
        session.add_all(rows)
        session.commit()
        return [row.id for row in rows]


def run_job(make_session, weather_for):
    def fake_get(url, timeout=None):
        latitude = float(url.split("latitude=")[1].split("&")[0])
        return weather_for(latitude)

    with mock.patch.object(background_tasks.db.session, "SessionLocal", make_session), \
            mock.patch.object(background_tasks.requests, "get", side_effect=fake_get) as get, \
            mock.patch.object(background_tasks.time, "sleep") as sleep:
        background_tasks.get_weather_data()
    get.pauses = [call.args[0] for call in sleep.call_args_list]
    return get


def stored(make_session):
    with make_session() as session:
        return {row.location_id: (row.date, row.value) for row in session.query(Eto)}


def test_todays_eto_is_calculated_and_stored_for_every_location(make_session):
    first, second = add_locations(make_session, (38.31, 23.73), (50.95, 3.03))

    get = run_job(make_session, lambda lat: Reply(200, {"daily": TODAY_WEATHER, "elevation": 112.5}))

    values = stored(make_session)
    assert set(values) == {first, second}
    for date, value in values.values():
        # The day Open-Meteo reports for the location, not the server's date: at 22:07 UTC it is already the
        # next day in Greece.
        assert date == datetime.date(2026, 6, 15)
        assert 0 < value < 15  # mm per day
    assert get.call_args.kwargs["timeout"] == 120
    assert get.call_args.kwargs["url"].startswith(settings.OPEN_METEO_FORECAST_URL + "?latitude=")


def test_a_location_whose_weather_fails_is_skipped_and_logged_and_the_others_are_stored(make_session, caplog):
    good, unreadable, unreachable, refused = add_locations(make_session, (38.31, 23.73), (40.0, 22.0), (41.0, 21.0),
                                                           (42.0, 20.0))

    def weather_for(latitude):
        if latitude == 40.0:
            return Reply(200, {"daily": {}, "elevation": 3.0})
        if latitude == 41.0:
            raise requests.ConnectionError("no route to Open-Meteo")
        if latitude == 42.0:
            return Reply(503, {})
        return Reply(200, {"daily": TODAY_WEATHER, "elevation": 112.5})

    with caplog.at_level(logging.INFO, logger="jobs.background_tasks"):
        run_job(make_session, weather_for)

    assert set(stored(make_session)) == {good}
    assert f"weather for location {unreadable} couldn't be read" in caplog.text
    assert f"Couldn't reach Open-Meteo for location {unreachable}" in caplog.text
    assert f"Open-Meteo answered HTTP 503 for location {refused}" in caplog.text
    assert "Stored today's ETo for 1 of 4 locations." in caplog.text


def test_the_job_does_nothing_without_locations(make_session):
    get = run_job(make_session, lambda lat: Reply(200, {}))

    assert get.call_count == 0
    assert stored(make_session) == {}


def test_a_failed_eto_history_fetch_is_logged(make_session, caplog):
    (location_id,) = add_locations(make_session, (38.31, 23.73))
    day = datetime.date.today() - datetime.timedelta(days=2)

    with make_session() as session, \
            mock.patch.object(omutils.openmeteo, "weather_api", side_effect=RuntimeError("Open-Meteo is down")), \
            caplog.at_level(logging.ERROR, logger="utils.omutils"):
        answer = omutils.fetch_historical_eto_for_location(
            location_id=location_id, latitude=38.31, longitude=23.73, from_date=day, to_date=day, db=session)

    assert answer is None
    assert f"Couldn't fetch or save the ETo of location {location_id} from {day} to {day}." in caplog.text


def test_a_busy_open_meteo_is_asked_again_after_a_pause(make_session, caplog):
    (location_id,) = add_locations(make_session, (38.31, 23.73))
    answers = iter([Reply(503, {}), Reply(429, {}), Reply(200, {"daily": TODAY_WEATHER, "elevation": 112.5})])

    get = run_job(make_session, lambda lat: next(answers))

    assert set(stored(make_session)) == {location_id}
    assert get.call_count == 3
    assert get.pauses == [background_tasks.FORECAST_RETRY_PAUSE_SECONDS] * 2


def test_an_unreachable_open_meteo_is_tried_three_times_then_the_location_is_skipped(make_session, caplog):
    (location_id,) = add_locations(make_session, (38.31, 23.73))

    def unreachable(lat):
        raise requests.Timeout("no answer")

    with caplog.at_level(logging.WARNING, logger="jobs.background_tasks"):
        get = run_job(make_session, unreachable)

    assert stored(make_session) == {}
    assert get.call_count == 3
    assert f"Couldn't reach Open-Meteo for location {location_id} (attempt 3 of 3)" in caplog.text


def test_a_refusal_that_isnt_about_load_is_not_tried_again(make_session, caplog):
    (location_id,) = add_locations(make_session, (38.31, 23.73))

    with caplog.at_level(logging.WARNING, logger="jobs.background_tasks"):
        get = run_job(make_session, lambda lat: Reply(400, {"reason": "bad request"}))

    assert get.call_count == 1
    assert get.pauses == []
    assert f"Open-Meteo answered HTTP 400 for location {location_id} (attempt 1 of 3)" in caplog.text
