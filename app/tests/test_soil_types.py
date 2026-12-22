"""
Soil types: a name is required (spaces alone don't count) and the wilting point must be lower than
the field capacity. On an update the rule is checked against the stored value of whichever of the two
isn't sent; values saved before the rule that break it don't block other edits as long as both are
kept, as in the dashboard (AddSoilType.types.ts).

Runs against an in-memory SQLite database, so the tests can check what was really stored.
"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api import deps
from api.api_v1.endpoints.dataset import router as dataset_router
from db.base_class import Base
from models import SoilTypeValues


@pytest.fixture
def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[SoilTypeValues.__table__])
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


def add(db, soil_type="loam", field_capacity=0.30, wilting_point=0.15) -> str:
    row = SoilTypeValues(soil_type=soil_type, field_capacity=field_capacity, wilting_point=wilting_point)
    db.add(row)
    db.commit()
    return str(row.id)


def saved(make_session, soil_id):
    with make_session() as s:
        row = s.query(SoilTypeValues).one()
        assert str(row.id) == soil_id
        return row.soil_type, row.field_capacity, row.wilting_point


def message(response) -> str:
    detail = response.json()["detail"]
    return detail if isinstance(detail, str) else " ".join(e["msg"] for e in detail)


# --- adding -------------------------------------------------------------------------------------------

def test_a_soil_type_is_added_with_its_name_tidied(client, make_session):
    r = client.post("/soil-types/", json={"soil_type": "  Clay Loam ", "field_capacity": 0.36, "wilting_point": 0.2})

    assert r.status_code == 200, r.text
    with make_session() as s:
        assert s.query(SoilTypeValues.soil_type).scalar() == "clay_loam"


@pytest.mark.parametrize("name", ["", "   ", "x" * 65])
def test_a_name_that_is_empty_or_too_long_is_refused(client, make_session, name):
    r = client.post("/soil-types/", json={"soil_type": name, "field_capacity": 0.3, "wilting_point": 0.1})

    assert r.status_code == 422
    with make_session() as s:
        assert s.query(SoilTypeValues).count() == 0


@pytest.mark.parametrize("wilting_point", [0.3, 0.35])
def test_a_wilting_point_not_below_the_field_capacity_is_refused(client, make_session, wilting_point):
    r = client.post("/soil-types/", json={"soil_type": "sand", "field_capacity": 0.3, "wilting_point": wilting_point})

    assert r.status_code == 422
    assert "must be lower than the field capacity (0.3)" in message(r)
    with make_session() as s:
        assert s.query(SoilTypeValues).count() == 0


@pytest.mark.parametrize("value", ["NaN", "Infinity"])
def test_a_share_that_is_not_a_number_is_refused(client, value):
    body = json.dumps({"soil_type": "sand", "field_capacity": 0.3, "wilting_point": 0.1}).replace("0.1", value)

    r = client.post("/soil-types/", content=body, headers={"Content-Type": "application/json"})

    assert r.status_code == 422
    assert message(r) == "Input should be a finite number"


# --- changing -----------------------------------------------------------------------------------------

def test_a_valid_change_is_saved(client, db, make_session):
    soil_id = add(db)

    r = client.put(f"/soil-types/{soil_id}/", json={"soil_type": "Sandy Loam", "field_capacity": 0.25, "wilting_point": 0.1})

    assert r.status_code == 200, r.text
    assert saved(make_session, soil_id) == ("sandy_loam", 0.25, 0.1)


@pytest.mark.parametrize("change", [
    {"field_capacity": 0.15},  # down to the stored wilting point
    {"field_capacity": 0.1},
    {"wilting_point": 0.3},  # up to the stored field capacity
    {"field_capacity": 0.2, "wilting_point": 0.25},
])
def test_a_change_breaking_the_rule_with_the_stored_values_is_refused(client, db, make_session, change):
    soil_id = add(db)

    r = client.put(f"/soil-types/{soil_id}/", json=change)

    assert r.status_code == 422
    assert "must be lower than the field capacity" in message(r)
    assert saved(make_session, soil_id) == ("loam", 0.30, 0.15)


@pytest.mark.parametrize("change", [
    {"soil_type": "   "},
    {"soil_type": None},
    {"field_capacity": None},
    {"wilting_point": None},
    {},
])
def test_an_empty_name_or_null_value_is_refused(client, db, make_session, change):
    soil_id = add(db)

    r = client.put(f"/soil-types/{soil_id}/", json=change)

    assert r.status_code == 422  # null used to reach the NOT NULL column: a 500
    assert saved(make_session, soil_id) == ("loam", 0.30, 0.15)


class TestSavedBeforeTheRule:
    """The values seeded at start-up (core/config.py) have the wilting point above the field capacity."""

    @pytest.fixture
    def soil_id(self, db):
        return add(db, soil_type="sand", field_capacity=0.12, wilting_point=0.35)

    def test_renaming_alone_is_allowed(self, client, make_session, soil_id):
        assert client.put(f"/soil-types/{soil_id}/", json={"soil_type": "coarse sand"}).status_code == 200
        assert saved(make_session, soil_id) == ("coarse_sand", 0.12, 0.35)

    def test_renaming_with_both_values_sent_unchanged_is_allowed(self, client, make_session, soil_id):
        # What the dashboard sends: the whole form.
        r = client.put(f"/soil-types/{soil_id}/", json={"soil_type": "coarse sand", "field_capacity": 0.12, "wilting_point": 0.35})

        assert r.status_code == 200, r.text
        assert saved(make_session, soil_id) == ("coarse_sand", 0.12, 0.35)

    def test_changing_a_value_without_fixing_the_rule_is_refused(self, client, make_session, soil_id):
        r = client.put(f"/soil-types/{soil_id}/", json={"field_capacity": 0.2, "wilting_point": 0.35})

        assert r.status_code == 422
        assert saved(make_session, soil_id) == ("sand", 0.12, 0.35)

    def test_fixing_the_values_is_allowed(self, client, make_session, soil_id):
        r = client.put(f"/soil-types/{soil_id}/", json={"field_capacity": 0.35, "wilting_point": 0.12})

        assert r.status_code == 200, r.text
        assert saved(make_session, soil_id) == ("sand", 0.35, 0.12)
