"""Dependencies shared by the endpoints: the database session, token checks, the account asking and the GateKeeper mode."""

from dataclasses import dataclass
from typing import Annotated, Generator, Optional

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from core.security import decode_token
from models import User
from crud import user

from core.config import settings
from db.session import SessionLocal
from utils import check_token_for_validity, gatekeeper_account

reusable_oauth2 = OAuth2PasswordBearer(tokenUrl="/api/v1/login/access-token/")


def get_db() -> Generator:
    """A database session for one request, closed when the request is done."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_jwt(
        token: Annotated[str, Depends(reusable_oauth2)],
        db: Annotated[Session, Depends(get_db)]
):
    """The request's bearer token once it is known to be valid, checked by GateKeeper or against the own accounts."""
    if not token:
        raise HTTPException(
            status_code=403,
            detail="Not authenticated"
        )

    # If you're using the gatekeeper, check whether the token in question is real
    if settings.USING_GATEKEEPER:
        if not check_token_for_validity(token=token, token_type="access"):
            raise HTTPException(
                status_code=400,
                detail="Error, invalid token"
            )
    else:
        user_id = decode_token(access_token=token)
        user_db = user.get(db=db, id=user_id)
        if not user_db:
            raise HTTPException(
                status_code=400,
                detail="Error, invalid token"
            )

    return token

def get_refresh_token(
        refresh_token: str = None
):
    """The refresh token from the request, once GateKeeper (when used) confirms it."""
    if not refresh_token:
        raise HTTPException(
            status_code=401,
            detail="Not authenticated"
        )

    # If you're using the gatekeeper, check whether the token in question is real
    if settings.USING_GATEKEEPER and not check_token_for_validity(token=refresh_token, token_type="refresh"):
        raise HTTPException(
            status_code=400,
            detail="Error, invalid token"
        )

    return refresh_token


@dataclass
class Account:
    """The account a request comes from: its name and its token, for the checks on who may change what."""
    username: str
    token: str

    def is_platform_admin(self) -> bool:
        """Whether GateKeeper says the account is a platform admin. Without GateKeeper the accounts are the
        operators' own, so every one of them counts as one."""
        if not settings.USING_GATEKEEPER:
            return True
        account = gatekeeper_account(self.token)
        return bool(account and account.get("is_platform_admin"))

    def may_change(self, owner: Optional[str]) -> bool:
        """Whether the account may delete or add to something `owner` added: its own, anything stored before
        owners were kept (owner None, as every account could before), and everything for a platform admin."""
        if owner is None or owner == self.username:
            return True
        return self.is_platform_admin()


def get_account(
        token: Annotated[str, Depends(get_jwt)],
        db: Annotated[Session, Depends(get_db)]
) -> Account:
    """The account behind a checked token: with GateKeeper the `username` claim of its token (GateKeeper has
    already vouched for it, so the claims are read without checking the signature again), without it the own
    account the token belongs to."""
    if settings.USING_GATEKEEPER:
        try:
            claims = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as error:
            raise HTTPException(status_code=400, detail="Error, invalid token") from error
        username = claims.get("username") or claims.get("user_id")
        if not username:
            raise HTTPException(status_code=400, detail="Error, the token names no account")
        return Account(username=str(username), token=token)
    return Account(username=get_current_user(token, db).username, token=token)


# Only use when you're expecting a token that came from PDM, not GK
def get_current_user(
        token: Annotated[str, Depends(get_jwt)],
        db: Annotated[Session, Depends(get_db)]
) -> User:
    """The own account the request's token belongs to (only without GateKeeper)."""
    user_id = decode_token(token)

    user_db = user.get(db=db, id=user_id)

    if not user_db:
        raise HTTPException(
            status_code=400,
            detail="User ID doesn't exist"
        )

    return user_db


def is_using_gatekeeper():
    """Refuses the request (400) when the service runs without GateKeeper."""
    if not settings.USING_GATEKEEPER:
        raise HTTPException(
            status_code=400,
            detail="Can't use this API without an instance of a gatekeeper"
        )


def is_not_using_gatekeeper():
    """Refuses the request (400) when the service runs with GateKeeper."""
    if settings.USING_GATEKEEPER:
        raise HTTPException(
            status_code=400,
            detail="Can't use this API while connected to a gatekeeper"
        )
