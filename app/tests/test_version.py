"""GET /version: the commit this image was built from, for the GateKeeper's version check."""

from fastapi.testclient import TestClient

import main
from init.init_gatekeeper import endpoints_to_register


def test_version_reports_the_commit_without_a_sign_in(monkeypatch):
    monkeypatch.setenv("OPENAGRI_COMMIT", "0a1b2c3d4e5f")
    response = TestClient(main.app).get("/version")   # outside "with": the start-up work doesn't run
    assert response.status_code == 200
    assert response.json() == {"service": "irrigation", "commit": "0a1b2c3d4e5f"}


def test_an_image_built_without_a_commit_says_so(monkeypatch):
    monkeypatch.delenv("OPENAGRI_COMMIT", raising=False)
    assert TestClient(main.app).get("/version").json() == {"service": "irrigation", "commit": ""}


def test_version_is_neither_documented_nor_registered_with_the_gatekeeper():
    assert "/version" not in main.app.openapi()["paths"]
    assert all("version" not in str(endpoint) for endpoint in endpoints_to_register())
