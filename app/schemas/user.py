"""Schemas of the service's own accounts."""

from pydantic import BaseModel, ConfigDict


class UserCreate(BaseModel):
    """A new account: e-mail address and password."""
    email: str
    password: str


class UserUpdate(BaseModel):
    """A new password for an account."""
    password: str


class UserMe(BaseModel):
    """The signed-in account's e-mail address."""
    email: str

    model_config = ConfigDict(from_attributes=True)
