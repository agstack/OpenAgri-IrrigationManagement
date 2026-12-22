"""Two repairs of the 22 December audit: one ETo row per location and day (no NaN, the location's own
coordinates), and locations and datasets that only their owner or a platform admin may delete."""
import datetime
import math
from datetime import timedelta
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import crud
from api import deps
from api.api_v1.endpoints.dataset import router as dataset_router
from api.api_v1.endpoints.eto import router as eto_router
from api.api_v1.endpoints.location import router as location_router
from db.base_class import Base
from models import Dataset, Eto, Location
from schemas import EtoCreate

DAY = datetime.date(2026, 6, 15)


@pytest.fixture
def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Location.__table__, Eto.__table__, Dataset.__table__])
    yield sessionmaker(bind=engine, autocommit=False, autoflush=False)
    engine.dispose()


@pytest.fixture
def db(make_session):
    session = make_session()
    yield session
    session.close()


def account(username, admin=False):
    acc = deps.Account(username=username, token="token")
    acc.is_platform_admin = lambda: admin
    return acc


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(dataset_router, prefix="/dataset")
    app.include_router(location_router, prefix="/location")
    app.include_router(eto_router, prefix="/eto")
    app.dependency_overrides[deps.get_db] = lambda: db
    app.dependency_overrides[deps.get_jwt] = lambda: "token"
    app.dependency_overrides[deps.get_account] = lambda: account("alice")
    with TestClient(app) as c:
        c.as_account = lambda acc: app.dependency_overrides.__setitem__(deps.get_account, lambda: acc)
        yield c


def a_location(db, owner="alice"):
    row = Location(latitude=38.0, longitude=23.7, owner=owner)
    db.add(row)
    db.commit()
    return row


def reading(hour=0, dataset_id="field-1"):
    return {"dataset_id": dataset_id, "date": (datetime.datetime(2024, 9, 20) + timedelta(hours=hour)).isoformat(),
            "soil_moisture_10": 7.3, "soil_moisture_20": 3.4, "soil_moisture_30": 2.2, "soil_moisture_40": 2.1,
            "soil_moisture_50": 1.4, "soil_moisture_60": 1.2, "rain": 0, "temperature": 20.5, "humidity": 72.1}


# --- one ETo row per location and day ------------------------------------------------------------------

def test_a_day_already_stored_is_left_alone_by_a_batch(db):
    location = a_location(db)
    first = crud.eto.batch_create(db, [EtoCreate(date=DAY, value=3.1, location_id=location.id)])
    again = crud.eto.batch_create(db, [EtoCreate(date=DAY, value=9.9, location_id=location.id),
                                       EtoCreate(date=DAY + timedelta(days=1), value=3.3, location_id=location.id)])
    assert len(first) == 1 and len(again) == 1
    rows = db.query(Eto).filter_by(location_id=location.id).order_by(Eto.date).all()
    assert [(r.date, r.value) for r in rows] == [(DAY, 3.1), (DAY + timedelta(days=1), 3.3)]


def test_the_database_refuses_a_second_row_for_a_day(db):
    location = a_location(db)
    db.add(Eto(date=DAY, value=1.0, location_id=location.id))
    db.commit()
    db.add(Eto(date=DAY, value=2.0, location_id=location.id))
    with pytest.raises(IntegrityError):
        db.commit()


def test_a_nan_is_never_an_eto_value():
    with pytest.raises(ValidationError):
        EtoCreate(date=DAY, value=math.nan, location_id=1)
    with pytest.raises(ValidationError):
        EtoCreate(date=DAY, value=math.inf, location_id=1)


def test_fetch_and_store_uses_the_locations_own_coordinates(client, db):
    location = a_location(db)
    with patch("api.api_v1.endpoints.eto.fetch_historical_eto_for_location") as fetch, \
            patch("api.api_v1.endpoints.eto._resolve_kc_value", return_value=None):
        fetch.return_value = {"calculations": []}
        response = client.get("/eto/fetch-and-store-eto/", params={
            "location_id": location.id, "latitude": 0.0, "longitude": 0.0,
            "from_date": "2026-06-01", "to_date": "2026-06-02"})
    assert response.status_code == 200, response.text
    assert fetch.call_args.kwargs["latitude"] == 38.0
    assert fetch.call_args.kwargs["longitude"] == 23.7


def test_fetch_and_store_for_an_unknown_location_is_a_404(client):
    response = client.get("/eto/fetch-and-store-eto/", params={
        "location_id": 404, "from_date": "2026-06-01", "to_date": "2026-06-02"})
    assert response.status_code == 404


# --- owners --------------------------------------------------------------------------------------------

def test_a_location_is_deleted_by_its_owner_or_a_platform_admin_only(client, db):
    location = a_location(db, owner="alice")
    client.as_account(account("bob"))
    assert client.delete(f"/location/{location.id}/").status_code == 403
    client.as_account(account("bob", admin=True))
    assert client.delete(f"/location/{location.id}/").status_code == 200
    legacy = a_location(db, owner=None)  # from before owners were kept: open to every account, as it was
    client.as_account(account("alice"))
    assert client.delete(f"/location/{legacy.id}/").status_code == 200


def test_an_upload_records_its_owner_and_others_may_neither_delete_nor_add(client, db):
    assert client.post("/dataset/", json=[reading(0), reading(1)]).status_code == 200
    assert {row.owner for row in db.query(Dataset).all()} == {"alice"}
    client.as_account(account("bob"))
    assert client.delete("/dataset/field-1/").status_code == 403
    assert client.post("/dataset/?append=true", json=[reading(2)]).status_code == 403
    assert db.query(Dataset).count() == 2
    client.as_account(account("alice"))
    assert client.post("/dataset/?append=true", json=[reading(2)]).status_code == 200
    assert client.delete("/dataset/field-1/").status_code == 200
    assert db.query(Dataset).count() == 0


def test_a_dataset_from_before_owners_were_kept_stays_open_to_every_account(client, db):
    db.add(Dataset(dataset_id="old", date=datetime.datetime(2024, 1, 1), owner=None))
    db.commit()
    client.as_account(account("bob"))
    assert client.delete("/dataset/old/").status_code == 200


def test_the_account_comes_from_the_tokens_username_claim():
    import jwt
    token = jwt.encode({"username": "carol", "user_id": 7}, "whatever", algorithm="HS256")
    with patch.object(deps.settings, "USING_GATEKEEPER", True):
        assert deps.get_account(token, db=None).username == "carol"
