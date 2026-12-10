"""Schemas shared by the endpoints."""

from pydantic import BaseModel


class Message(BaseModel):
    """A short answer for the person who made the request."""
    message: str
