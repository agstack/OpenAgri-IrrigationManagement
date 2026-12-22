"""Database model of a location."""

from typing import List

from sqlalchemy import Column, Integer, Float, String
from sqlalchemy.orm import relationship, Mapped

from db.base_class import Base


class Location(Base):
    """A point (the centre of a parcel) whose ETo is stored; deleting it deletes its ETo values."""
    __tablename__ = 'location'
    id = Column(Integer, primary_key=True, unique=True, nullable=False)

    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    # The account that added it; it, or a platform admin, may delete it (None: from before this was kept, anyone may).
    owner = Column(String, nullable=True)

    calculations: Mapped[List["Eto"]] = relationship(back_populates="location", cascade="all, delete-orphan")
