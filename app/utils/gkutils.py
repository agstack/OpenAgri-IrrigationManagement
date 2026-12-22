"""GateKeeper: signing out and checking tokens, each within GATEKEEPER_TIMEOUT_SECONDS."""

import requests
from fastapi import HTTPException
from requests import RequestException

from core import settings
from core.config import GATEKEEPER_TIMEOUT_SECONDS


def gatekeeper_logout(
        refresh_token: str
):
    """Signs out of GateKeeper with a refresh token; refuses with 400 when GateKeeper can't or won't."""
    try:
        response = requests.post(
            url=str(settings.GATEKEEPER_BASE_URL).strip("/") + "/api/logout/",
            headers={"Content-Type": "application/json"},
            json={
                "refresh": "{}".format(refresh_token)
            },
            timeout=GATEKEEPER_TIMEOUT_SECONDS
        )
    except RequestException as error:
        raise HTTPException(
            status_code=400,
            detail="Error, can't connect to gatekeeper instance [{}]".format(error)
        ) from error

    if response.status_code == 400:
        raise HTTPException(
            status_code=400,
            detail="Error, missing refresh token"
        )

    if response.status_code == 500:
        raise HTTPException(
            status_code=400,
            detail="Error, gatekeeper returned a 500!"
        )

def gatekeeper_account(token: str):
    """What GateKeeper knows about the signed-in account (its /api/me/), or None when it can't say."""
    try:
        response = requests.get(
            url=str(settings.GATEKEEPER_BASE_URL).strip("/") + "/api/me/",
            headers={"Authorization": "Bearer {}".format(token)},
            timeout=GATEKEEPER_TIMEOUT_SECONDS
        )
    except RequestException:
        return None
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def check_token_for_validity(
        token: str,
        token_type: str
):
    """Whether GateKeeper accepts a token (`token_type` is access or refresh): True only on its 200, False on
    its 400 (a token it refuses).

    400 when the token is missing; 503 when GateKeeper can't be reached or gives any other answer (busy,
    failing), never a yes: a refusal to check is not a valid token.
    """
    try:
        response = requests.post(
            url=str(settings.GATEKEEPER_BASE_URL).strip("/") + "/api/validate_token/",
            headers={"Content-Type": "application/json"},
            json={
                "token": token,
                "token_type": token_type # Can be either access or refresh
            },
            timeout=GATEKEEPER_TIMEOUT_SECONDS
        )
    except RequestException as error:
        raise HTTPException(
            status_code=503,
            detail="Error, can't connect to gatekeeper instance [{}]".format(error)
        ) from error

    if response.status_code == 200:
        return True

    if response.status_code == 400:

        response_json = response.json()

        if "error" in response_json:
            error_message = response_json["error"]

            if error_message == "Token is required":
                raise HTTPException(
                    status_code=400,
                    detail="Error, missing token"
                )
        return False

    raise HTTPException(
        status_code=503,
        detail="GateKeeper could not check the sign-in (HTTP {}). Please try again later.".format(response.status_code)
    )
