"""Schema of a sign-in's tokens."""

from pydantic import BaseModel


class Token(BaseModel):
    """The access and refresh tokens of a sign-in."""
    access_token: str
    refresh_token: str
    token_type: str
