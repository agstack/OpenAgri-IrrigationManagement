"""Registering the service's endpoints with GateKeeper at start-up, so GateKeeper can pass requests on."""

import logging

import requests
from requests import RequestException

from core.config import GATEKEEPER_TIMEOUT_SECONDS, settings

from api.api_v1.endpoints import dataset, eto, location

logger = logging.getLogger(__name__)

# The routers whose endpoints GateKeeper passes on to this service, with their prefixes under /api/v1/.
ROUTERS_TO_REGISTER = (
    ("/dataset", dataset.router),
    ("/eto", eto.router),
    ("/location", location.router),
)


def endpoints_to_register():
    """Every (path, methods) of the routers GateKeeper passes on, the paths with their prefixes."""
    # The routes are read from the routers themselves, because FastAPI 0.13x and later no longer copies routes
    # into a router that includes them.
    return [
        (prefix + route.path, route.methods)
        for prefix, router in ROUTERS_TO_REGISTER
        for route in router.routes
    ]


def _logout(refresh: str) -> None:
    try:
        requests.post(
            url=str(settings.GATEKEEPER_BASE_URL) + "/api/logout/",
            headers={"Content-Type": "application/json"},
            json={"refresh": refresh},
            timeout=GATEKEEPER_TIMEOUT_SECONDS
        )
    except RequestException:
        logger.warning("Couldn't sign out of GateKeeper after registering the endpoints.", exc_info=True)


def register_apis_to_gatekeeper():
    """Signs in to GateKeeper, registers every endpoint and signs out.

    A GateKeeper that can't be reached or refuses the sign-in is logged and the service starts all the same, without
    its endpoints registered; a refused endpoint is logged and the others are still registered.
    """
    try:
        response = requests.post(
            url=str(settings.GATEKEEPER_BASE_URL) + "/api/login/",
            headers={"Content-Type": "application/json"},
            json={
                "username": "{}".format(settings.GATEKEEPER_USERNAME),
                "password": "{}".format(settings.GATEKEEPER_PASSWORD)
            },
            timeout=GATEKEEPER_TIMEOUT_SECONDS
        )
    except RequestException:
        logger.exception("Couldn't reach GateKeeper at %s, so the endpoints are not registered there.",
                         settings.GATEKEEPER_BASE_URL)
        return

    try:
        tokens = response.json()
    except ValueError:
        tokens = None
    if not isinstance(tokens, dict) or "access" not in tokens or "refresh" not in tokens:
        logger.error("GateKeeper refused to sign in %s (HTTP %s), so the endpoints are not registered there. "
                     "Check GATEKEEPER_USERNAME and GATEKEEPER_PASSWORD.",
                     settings.GATEKEEPER_USERNAME, response.status_code)
        return

    endpoints = endpoints_to_register()
    registered = 0
    for path, methods in endpoints:
        endpoint = "api/v1/" + path.strip("/")
        try:
            reply = requests.post(
                url=str(settings.GATEKEEPER_BASE_URL) + "/api/register_service/",
                headers={"Content-Type": "application/json", "Authorization" : "Bearer {}".format(tokens["access"])},
                json={
                    "base_url": "http://{}:{}/".format(settings.SERVICE_NAME, settings.SERVICE_PORT),
                    "service_name": settings.SERVICE_NAME,
                    "endpoint": endpoint,
                    "methods": list(methods)
                },
                timeout=GATEKEEPER_TIMEOUT_SECONDS
            )
        except RequestException:
            logger.exception("Lost GateKeeper while registering %s; %s of %s endpoints were registered.",
                             endpoint, registered, len(endpoints))
            _logout(tokens["refresh"])
            return

        if 200 <= reply.status_code < 300:
            registered += 1
        else:
            logger.warning("GateKeeper refused to register %s (HTTP %s): %s",
                           endpoint, reply.status_code, reply.text[:200])

    logger.info("Registered %s of %s endpoints with GateKeeper.", registered, len(endpoints))
    _logout(tokens["refresh"])
