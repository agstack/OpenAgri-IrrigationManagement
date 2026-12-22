"""Database model of a stored ETo value."""

from sqlalchemy import Column, Integer, Date, ForeignKey, Float, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base_class import Base


class Eto(Base):
    """The reference evapotranspiration (mm) of a location on one day; one row per location and day."""
    __tablename__ = 'eto'
    __table_args__ = (UniqueConstraint('location_id', 'date', name='uq_eto_location_date'),)
    id = Column(Integer, primary_key=True, unique=True, nullable=False)

    date = Column(Date, nullable=False)
    value = Column(Float, nullable=False)

    location_id: Mapped[int] = mapped_column(ForeignKey("location.id"))
    location: Mapped["Location"] = relationship(back_populates="calculations")
