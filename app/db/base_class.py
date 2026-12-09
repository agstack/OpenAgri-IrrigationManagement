"""The base class of the database models."""

from typing import Any

from sqlalchemy.ext.declarative import declared_attr
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class of the models: each model's table is named after the class, in lower case."""
    id: Any
    __name__: str

    @declared_attr
    def __tablename__(cls) -> str:
        """The table name: the class name in lower case."""
        return cls.__name__.lower()
