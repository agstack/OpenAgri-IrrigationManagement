"""Tokens and passwords for the service's own accounts (used without GateKeeper)."""

from datetime import datetime, timedelta

from fastapi import HTTPException
from pydantic import ValidationError

from .config import settings
from passlib.context import CryptContext

import jwt

pwd_context = CryptContext(schemes=["argon2"])


def _create_jwt(
        expiration_time: datetime,
        subject: str
) -> str:
    to_encode = {"exp": expiration_time, "sub": str(subject)}
    return jwt.encode(payload=to_encode, key=settings.JWT_KEY, algorithm=settings.JWT_ALGORITHM)


def create_token(
        subject: str,
        expiration_time: int
) -> str:
    """A signed token for `subject` that expires after `expiration_time` minutes."""
    expire = datetime.now() + timedelta(minutes=expiration_time)

    return _create_jwt(expiration_time=expire, subject=subject)


def decode_token(
        access_token: str
) -> int:
    """The subject of a valid token; refuses an invalid or expired one with 403."""
    try:
        payload = jwt.decode(
            access_token, settings.JWT_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except (jwt.PyJWTError, ValidationError) as error:
        raise HTTPException(
            status_code=403,
            detail="Could not validate credentials",
        ) from error

    return payload["sub"]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Whether a password matches its stored hash."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """The hash under which a password is stored (Argon2)."""
    return pwd_context.hash(password)
