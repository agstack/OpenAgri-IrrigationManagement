"""
What the service does when something outside it fails: the database, GateKeeper, Open-Meteo or OpenTopoData.

A failure is answered with an error (never with a success message), the database session is rolled back so the
next request can use it, and the cause is written to the log. Calls to GateKeeper have a time limit, so a
GateKeeper that stops answering can't hold a request for ever.

Runs against an in-memory SQLite database; every outside service is replaced by a fake.
"""
import datetime
import logging
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from api import deps
from api.api_v1.endpoints import location as location_endpoints
from api.api_v1.endpoints import user as user_endpoints
from api.api_v1.endpoints.dataset import router as dataset_router
from core.config import GATEKEEPER_TIMEOUT_SECONDS, SOIL_WILTING_POINTS, settings
from crud import location as crud_location
from db.base_class import Base
from models import Dataset, Location, SoilTypeValues
from schemas import LocationCreate
from utils import gkutils

PARCEL = "POLYGON ((23.7280 38.3090, 23.7300 38.3090, 23.7300 38.3110, 23.7280 38.3110, 23.7280 38.3090))"


@pytest.fixture
def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autocommit=False, autoflush=False)
    engine.dispose()


@pytest.fixture
def db(make_session):
    session = make_session()
    yield session
    session.close()


def client_for(router, db, prefix=""):
    app = FastAPI()
    app.include_router(router, prefix=prefix)
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[deps.get_jwt] = lambda: "token"
    app.dependency_overrides[deps.get_account] = lambda: deps.Account(username="tester", token="token")
    return TestClient(app)


def commit_fails_once():
    """The next commit raises a database error, as when the database goes away in the middle of a request."""
    real = Session.commit
    state = {"failed": False}

    def commit(self):
        if not state["failed"]:
            state["failed"] = True
            raise OperationalError("COMMIT", {}, Exception("the database went away"))
        return real(self)

    return mock.patch.object(Session, "commit", commit)


class Reply:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body
        self.text = str(body)

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


def elevation_found(*args, **kwargs):
    return Reply(200, {"results": [{"elevation": 112.5}]})


# --- The database ---------------------------------------------------------------------------------------------

def test_a_failed_save_is_rolled_back_logged_and_reported_as_nothing_saved(db, caplog):
    with commit_fails_once(), caplog.at_level(logging.ERROR, logger="crud.base"):
        saved = crud_location.create(db=db, obj_in=LocationCreate(latitude=38.31, longitude=23.73))

    assert saved is None
    assert "Couldn't save a Location" in caplog.text
    # The session was rolled back, so it can be used again straight away.
    assert crud_location.create(db=db, obj_in=LocationCreate(latitude=38.31, longitude=23.73)) is not None
    assert db.query(Location).count() == 1


def test_adding_a_location_the_database_refuses_is_an_error_not_a_success(db):
    client = client_for(location_endpoints.router, db)
    with mock.patch.object(location_endpoints.requests, "get", side_effect=elevation_found), commit_fails_once():
        response = client.post("/parcel-wkt/", json={"coordinates": PARCEL})

    assert response.status_code == 500
    assert "not saved" in response.json()["detail"]
    assert db.query(Location).count() == 0


def test_deleting_a_location_the_database_refuses_is_an_error_not_a_success(db):
    client = client_for(location_endpoints.router, db)
    with mock.patch.object(location_endpoints.requests, "get", side_effect=elevation_found):
        assert client.post("/parcel-wkt/", json={"coordinates": PARCEL}).status_code == 200
    location_id = db.query(Location).one().id

    with commit_fails_once():
        response = client.delete(f"/{location_id}/")

    assert response.status_code == 500
    assert "not deleted" in response.json()["detail"]
    db.expire_all()
    assert db.query(Location).count() == 1


def test_the_elevation_lookup_uses_the_configured_address(db):
    client = client_for(location_endpoints.router, db)
    with mock.patch.object(location_endpoints.requests, "get", side_effect=elevation_found) as get, \
            mock.patch.object(settings, "OPENTOPODATA_URL", "https://elevation.example/v1/eudem25m"):
        assert client.post("/parcel-wkt/", json={"coordinates": PARCEL}).status_code == 200

    assert get.call_args.kwargs["url"].startswith("https://elevation.example/v1/eudem25m?locations=38.31")


def test_deleting_a_dataset_the_database_refuses_is_logged_and_nothing_is_lost(db, caplog):
    db.add(Dataset(dataset_id="field-1"))
    db.commit()
    client = client_for(dataset_router, db)

    with mock.patch("sqlalchemy.orm.Query.delete", side_effect=OperationalError("DELETE", {}, Exception("gone"))), \
            caplog.at_level(logging.ERROR, logger="api.api_v1.endpoints.dataset"):
        response = client.delete("/field-1/")

    assert response.status_code == 400
    assert response.json()["detail"] == "Could not delete dataset"
    assert "Couldn't delete dataset field-1" in caplog.text
    assert client.get("/", params={}).json() == ["field-1"]


def test_an_upload_the_database_refuses_is_logged(db, caplog):
    client = client_for(dataset_router, db)
    reading = {"dataset_id": "field-2", "date": "2025-06-01T06:00:00", "soil_moisture_10": 30, "soil_moisture_20": 30,
               "soil_moisture_30": 30, "soil_moisture_40": 30, "soil_moisture_50": 30, "soil_moisture_60": 30,
               "rain": 0, "temperature": 20, "humidity": 60}

    with commit_fails_once(), caplog.at_level(logging.ERROR, logger="api.api_v1.endpoints.dataset"):
        response = client.post("/", json=[reading])

    assert response.status_code == 500
    assert "Couldn't save an upload of 1 readings" in caplog.text


def test_an_unknown_soil_type_is_refused_by_the_analysis_and_the_irrigation_chart_alike(db):
    db.add(Dataset(dataset_id="field-3", date=datetime.datetime(2025, 6, 1, 6), soil_moisture_10=30.0,
                   soil_moisture_20=30.0, soil_moisture_30=30.0, soil_moisture_40=30.0, soil_moisture_50=30.0,
                   soil_moisture_60=30.0, rain=0.0, temperature=20.0, humidity=60.0))
    db.commit()
    client = client_for(dataset_router, db)

    for path in ("/field-3/analysis/", "/field-3/irrigation-datapoints/"):
        response = client.get(path, params={"soil": "00000000-0000-0000-0000-000000000001"})
        assert response.status_code == 404
        assert response.json()["detail"] == "Soil type not found"


# --- Start-up: the built-in soil types ----------------------------------------------------------------------

def test_the_built_in_soil_types_are_added_once_and_edited_ones_are_kept(make_session):
    from init import init_soil_values

    with make_session() as session:
        session.add(SoilTypeValues(soil_type="loam", field_capacity=0.31, wilting_point=0.12))
        session.commit()

    with mock.patch.object(init_soil_values, "SessionLocal", make_session):
        init_soil_values.insert_soil_values_into_db()
        init_soil_values.insert_soil_values_into_db()

    with make_session() as session:
        rows = {row.soil_type: (row.field_capacity, row.wilting_point) for row in session.query(SoilTypeValues)}
    assert set(rows) == set(SOIL_WILTING_POINTS)
    assert rows["loam"] == (0.31, 0.12)
    assert rows["sand"] == tuple(SOIL_WILTING_POINTS["sand"])


# --- GateKeeper -----------------------------------------------------------------------------------------------

def test_token_checks_and_sign_outs_have_a_time_limit():
    with mock.patch.object(gkutils.requests, "post", return_value=Reply(200, {})) as post:
        assert gkutils.check_token_for_validity(token="t", token_type="access") is True
        gkutils.gatekeeper_logout(refresh_token="r")

    assert [call.kwargs["timeout"] for call in post.call_args_list] == [GATEKEEPER_TIMEOUT_SECONDS] * 2


def test_a_gatekeeper_that_is_not_answering_is_an_error_naming_it():
    import requests

    with mock.patch.object(gkutils.requests, "post", side_effect=requests.Timeout("no answer")):
        with pytest.raises(Exception) as raised:
            gkutils.check_token_for_validity(token="t", token_type="access")

    assert raised.value.status_code == 503
    assert "can't connect to gatekeeper" in raised.value.detail
    assert isinstance(raised.value.__cause__, requests.Timeout)


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_a_gatekeeper_that_cannot_check_a_token_is_an_error_and_never_a_yes(status):
    with mock.patch.object(gkutils.requests, "post", return_value=Reply(status, {})):
        with pytest.raises(Exception) as raised:
            gkutils.check_token_for_validity(token="t", token_type="access")

    assert raised.value.status_code == 503
    assert f"HTTP {status}" in raised.value.detail


def test_a_token_gatekeeper_refuses_is_not_valid():
    with mock.patch.object(gkutils.requests, "post", return_value=Reply(400, {"error": "Invalid access token"})):
        assert gkutils.check_token_for_validity(token="t", token_type="access") is False


def test_registering_through_gatekeeper_succeeds_when_gatekeeper_creates_the_account(db):
    client = client_for(user_endpoints.router, db)
    with mock.patch.object(settings, "USING_GATEKEEPER", True), \
            mock.patch.object(user_endpoints.requests, "post", return_value=Reply(201, {"success": True})) as post:
        response = client.post("/register/", json={"email": "farmer@example.org", "password": "Secret123"})

    assert response.status_code == 200
    assert response.json() == {"message": "You have successfully registered!"}
    assert post.call_args.kwargs["timeout"] == GATEKEEPER_TIMEOUT_SECONDS


def test_registering_through_gatekeeper_is_refused_when_gatekeeper_refuses(db):
    client = client_for(user_endpoints.router, db)
    with mock.patch.object(settings, "USING_GATEKEEPER", True), \
            mock.patch.object(user_endpoints.requests, "post", return_value=Reply(400, {"error": "taken"})):
        response = client.post("/register/", json={"email": "farmer@example.org", "password": "Secret123"})

    assert response.status_code == 400
