"""
Registration of the service's endpoints with GateKeeper at start-up.

GateKeeper is replaced by a fake that answers the sign-in and records every request, so nothing leaves the test.
The registration reads the routes of the dataset, eto and location routers; FastAPI 0.13x and later no longer
copies routes into a router that includes them, which broke start-up once, so this is checked here. A GateKeeper
that refuses or doesn't answer is logged, and the service starts all the same.
"""
import logging
from unittest import mock

import requests

from api.api_v1.endpoints import dataset, eto, location
from core.config import GATEKEEPER_TIMEOUT_SECONDS
from init.init_gatekeeper import endpoints_to_register, register_apis_to_gatekeeper


class _Answer:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _register():
    calls = []

    def fake_post(url, headers=None, json=None, **kwargs):
        calls.append((url, json))
        return _Answer({"access": "access-token", "refresh": "refresh-token"} if url.endswith("/api/login/") else {})

    with mock.patch("init.init_gatekeeper.requests.post", side_effect=fake_post):
        register_apis_to_gatekeeper()
    return calls


def test_every_route_of_the_three_routers_is_registered_under_its_prefix():
    calls = _register()
    registered = {
        (body["endpoint"], tuple(sorted(body["methods"])))
        for url, body in calls
        if url.endswith("/api/register_service/")
    }
    expected = {
        ("api/v1/" + (prefix + route.path).strip("/"), tuple(sorted(route.methods)))
        for prefix, router in (("/dataset", dataset.router), ("/eto", eto.router), ("/location", location.router))
        for route in router.routes
    }
    assert registered == expected
    assert ("api/v1/dataset/{dataset_id}", ("GET",)) in registered


def test_signs_in_first_and_signs_out_at_the_end():
    calls = _register()
    assert calls[0][0].endswith("/api/login/")
    assert calls[-1][0].endswith("/api/logout/")
    assert calls[-1][1] == {"refresh": "refresh-token"}


def _register_with(answer_for):
    calls = []

    def fake_post(url, headers=None, json=None, **kwargs):
        calls.append((url, json, kwargs.get("timeout")))
        return answer_for(url, json)

    with mock.patch("init.init_gatekeeper.requests.post", side_effect=fake_post):
        register_apis_to_gatekeeper()
    return calls


def test_every_call_to_gatekeeper_has_a_time_limit():
    calls = _register_with(lambda url, body: _Answer({"access": "a", "refresh": "r"}))
    assert {timeout for _, _, timeout in calls} == {GATEKEEPER_TIMEOUT_SECONDS}


def test_a_refused_sign_in_is_logged_and_the_service_still_starts(caplog):
    class Refused(_Answer):
        status_code = 401

    with caplog.at_level(logging.ERROR, logger="init.init_gatekeeper"):
        calls = _register_with(lambda url, body: Refused({"detail": "No active account found"}))

    assert len(calls) == 1  # only the sign-in: nothing is registered
    assert "GateKeeper refused to sign in" in caplog.text
    assert "HTTP 401" in caplog.text


def test_an_unreachable_gatekeeper_is_logged(caplog):
    def unreachable(url, body):
        raise requests.ConnectionError("no route to GateKeeper")

    with caplog.at_level(logging.ERROR, logger="init.init_gatekeeper"):
        calls = _register_with(unreachable)

    assert len(calls) == 1
    assert "Couldn't reach GateKeeper" in caplog.text


def test_a_refused_endpoint_is_logged_and_the_others_are_still_registered(caplog):
    class Refused(_Answer):
        status_code = 400
        text = '{"error": "refused"}'

    def answer_for(url, body):
        if url.endswith("/api/register_service/") and body["endpoint"] == "api/v1/location":
            return Refused({})
        return _Answer({"access": "a", "refresh": "r"})

    with caplog.at_level(logging.INFO, logger="init.init_gatekeeper"):
        calls = _register_with(answer_for)

    registrations = [body["endpoint"] for url, body, _ in calls if url.endswith("/api/register_service/")]
    assert "api/v1/location" in registrations
    assert len(registrations) == len(endpoints_to_register())
    assert "GateKeeper refused to register api/v1/location (HTTP 400)" in caplog.text
    assert f"Registered {len(registrations) - 1} of {len(registrations)} endpoints" in caplog.text
    assert calls[-1][0].endswith("/api/logout/")
