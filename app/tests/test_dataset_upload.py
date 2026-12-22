"""
Uploading soil moisture datasets: the dataset name and every value are checked, a name that is
already taken is refused unless the readings are added to it on purpose, and one upload is saved
all or nothing.

Runs against an in-memory SQLite database, so the tests can check what was really stored.
"""
import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import deps
from api.api_v1.endpoints.dataset import router as dataset_router
from db.base_class import Base
from models import Dataset, SoilTypeValues


@pytest.fixture
def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Dataset.__table__, SoilTypeValues.__table__])
    yield sessionmaker(bind=engine, autocommit=False, autoflush=False)
    engine.dispose()


@pytest.fixture
def db(make_session):
    session = make_session()
    yield session
    session.close()


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(dataset_router)
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[deps.get_jwt] = lambda: "token"
    app.dependency_overrides[deps.get_account] = lambda: deps.Account(username="tester", token="token")
    with TestClient(app) as c:
        yield c


def stored(make_session, dataset_id=None):
    """How many readings were committed (for one dataset, or in all)."""
    with make_session() as s:
        query = s.query(Dataset)
        if dataset_id is not None:
            query = query.filter(Dataset.dataset_id == dataset_id)
        return query.count()


def reading(hour=0, dataset_id="field-1", **changes):
    row = {
        "dataset_id": dataset_id,
        "date": (datetime(2024, 9, 20) + timedelta(hours=hour)).strftime("%Y-%m-%d %H:%M:%S"),
        "soil_moisture_10": 7.34, "soil_moisture_20": 3.49, "soil_moisture_30": 2.22,
        "soil_moisture_40": 2.15, "soil_moisture_50": 1.46, "soil_moisture_60": 1.25,
        "rain": 0, "temperature": 20.52, "humidity": 72.17,
    }
    row.update(changes)
    return row


def upload(hours=3, **changes):
    return [reading(hour, **changes) for hour in range(hours)]


# --- names --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "field-1", "Field 1", "plot_v2", "a", "x" * 64, "Χωράφι 3", "2024", "Weights 2",
])
def test_good_names_are_accepted(client, make_session, name):
    r = client.post("/", json=upload(dataset_id=name))

    assert r.status_code == 200, r.text
    assert stored(make_session, name) == 3


def test_the_name_is_trimmed(client, make_session):
    assert client.post("/", json=upload(dataset_id="  field-1 ")).status_code == 200
    assert stored(make_session, "field-1") == 3


@pytest.mark.parametrize("name, message", [
    ("", "The dataset name is empty."),
    ("   ", "The dataset name is empty."),
    ("x" * 65, "The dataset name has 65 characters; use at most 64."),
    ("plot.v2", "Use only letters, digits, spaces, underscores (_) and hyphens (-) in the dataset name."),
    ("a#b", "Use only letters"),
    ("a?b", "Use only letters"),
    ("50%", "Use only letters"),
    ("a/b", "Use only letters"),
    ("soil-types", "'soil-types' can't be a dataset name"),
    ("Weights", "'Weights' can't be a dataset name"),
    ("soil-moisture", "can't be a dataset name"),
])
def test_bad_names_are_refused_and_nothing_is_saved(client, make_session, name, message):
    r = client.post("/", json=upload(dataset_id=name))

    assert r.status_code == 422
    assert message in r.json()["detail"][0]["msg"]
    assert stored(make_session) == 0


# --- values -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change", [
    {"soil_moisture_10": -0.1},
    {"soil_moisture_60": 100.1},
    {"rain": -1},
    {"temperature": -90.5},
    {"temperature": 71},
    {"humidity": -1},
    {"humidity": 101},
    {"humidity": None},
    {"soil_moisture_30": None},
    {"rain": "a lot"},
])
def test_impossible_or_missing_values_are_refused_and_nothing_is_saved(client, make_session, change):
    rows = upload()
    rows[1].update(change)  # one bad reading among good ones

    r = client.post("/", json=rows)

    assert r.status_code == 422, r.text
    assert stored(make_session) == 0


@pytest.mark.parametrize("missing", ["soil_moisture_20", "rain", "temperature", "humidity", "date", "dataset_id"])
def test_every_value_is_required(client, make_session, missing):
    rows = upload()
    del rows[0][missing]

    assert client.post("/", json=rows).status_code == 422
    assert stored(make_session) == 0


@pytest.mark.parametrize("value", ["NaN", "Infinity"])
def test_rain_that_is_not_a_number_is_refused(client, make_session, value):
    body = json.dumps(upload()).replace('"rain": 0', '"rain": ' + value, 1)

    r = client.post("/", content=body, headers={"Content-Type": "application/json"})

    assert r.status_code == 422  # not a 500 from failing to repeat the NaN in the answer
    assert r.json()["detail"][0]["msg"] == "Input should be a finite number"
    assert stored(make_session) == 0


def test_limits_are_allowed(client, make_session):
    rows = [reading(0, soil_moisture_10=0, soil_moisture_20=100, temperature=-90, humidity=0, rain=0),
            reading(1, temperature=70, humidity=100, rain=250.5)]

    assert client.post("/", json=rows).status_code == 200
    assert stored(make_session) == 2


def test_an_empty_upload_is_refused(client):
    r = client.post("/", json=[])

    assert r.status_code == 422
    assert r.json()["detail"] == "The upload has no readings."


# --- names already taken ------------------------------------------------------------------------------

def test_a_name_that_is_taken_is_refused_and_nothing_is_added(client, make_session):
    assert client.post("/", json=upload(hours=2)).status_code == 200

    r = client.post("/", json=upload(hours=5))

    assert r.status_code == 409
    assert "'field-1' already exists" in r.json()["detail"]
    assert stored(make_session, "field-1") == 2


def test_retrying_an_upload_that_arrived_does_not_double_it(client, make_session):
    rows = upload(hours=24)
    assert client.post("/", json=rows).status_code == 200

    assert client.post("/", json=rows).status_code == 409
    assert stored(make_session) == 24


def test_names_differing_in_capitals_are_different_datasets(client, make_session):
    assert client.post("/", json=upload(dataset_id="field-1")).status_code == 200
    assert client.post("/", json=upload(dataset_id="Field-1")).status_code == 200
    assert sorted(client.get("/").json()) == ["Field-1", "field-1"]


def test_readings_can_be_added_to_a_dataset_on_purpose(client, make_session):
    assert client.post("/", json=upload(hours=2)).status_code == 200

    r = client.post("/?append=true", json=[reading(hour) for hour in range(2, 6)])

    assert r.status_code == 200, r.text
    assert stored(make_session, "field-1") == 6


def test_append_to_a_new_name_creates_it(client, make_session):
    assert client.post("/?append=true", json=upload()).status_code == 200
    assert stored(make_session, "field-1") == 3


def test_an_upload_naming_a_taken_and_a_new_dataset_saves_neither(client, make_session):
    assert client.post("/", json=upload(dataset_id="old")).status_code == 200

    r = client.post("/", json=upload(dataset_id="new") + upload(dataset_id="old"))

    assert r.status_code == 409
    assert stored(make_session, "new") == 0
    assert stored(make_session, "old") == 3


# --- one transaction ----------------------------------------------------------------------------------

def test_an_upload_is_saved_with_one_commit(client, db, make_session):
    with patch.object(db, "commit", wraps=db.commit) as commit:
        assert client.post("/", json=upload(hours=48)).status_code == 200

    assert commit.call_count == 1
    assert stored(make_session) == 48


def test_a_database_error_saves_nothing_and_says_so(client, db, make_session):
    with patch.object(db, "commit", side_effect=OperationalError("INSERT", {}, Exception("down"))):
        r = client.post("/", json=upload(hours=10))

    assert r.status_code == 500
    assert "nothing was saved" in r.json()["detail"]
    assert stored(make_session) == 0


# --- datasets stored before these checks --------------------------------------------------------------

def test_datasets_stored_before_the_checks_can_still_be_read_and_deleted(client, db, make_session):
    # A name taken from "plot.v2.csv" by the old dashboard, and a depth stored as missing.
    db.add_all([Dataset(dataset_id="plot", date=datetime(2024, 9, 20, h), soil_moisture_10=20.0,
                        soil_moisture_20=None, soil_moisture_30=20.0, soil_moisture_40=20.0, soil_moisture_50=20.0,
                        soil_moisture_60=20.0, rain=0.0, temperature=20.0, humidity=60.0) for h in range(3)])
    db.commit()

    points = client.get("/plot/irrigation-datapoints/")
    assert points.status_code == 200, points.text
    assert len(points.json()["data_points"]) == 3
    assert client.delete("/plot/").status_code == 200
    assert stored(make_session) == 0
