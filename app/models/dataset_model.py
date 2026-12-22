"""Database models of soil moisture readings and soil types."""

import uuid

from sqlalchemy import Column, Integer, Float, DateTime, String
from sqlalchemy.dialects.postgresql import UUID

from db.base_class import Base


class Dataset(Base):
    """One soil moisture reading of a dataset: moisture at six depths, rain, temperature and humidity."""
    __tablename__ = "dataset"

    id = Column(Integer, primary_key=True)
    dataset_id = Column(String)
    # Date and time of the reading (UTC when it was sent with an offset); see the dataset schema.
    date = Column(DateTime)
    soil_moisture_10 = Column(Float)
    soil_moisture_20 = Column(Float)
    soil_moisture_30 = Column(Float)
    soil_moisture_40 = Column(Float)
    soil_moisture_50 = Column(Float)
    soil_moisture_60 = Column(Float)
    rain = Column(Float)
    temperature = Column(Float)
    humidity = Column(Float)
    # The account that uploaded it; it, or a platform admin, may delete the dataset or add to it (None: from before
    # this was kept, anyone may).
    owner = Column(String, nullable=True)


class SoilTypeValues(Base):
    """A soil type with its field capacity and wilting point, as shares of the soil volume."""
    __tablename__ = "soil_type_values"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, nullable=False)
    soil_type = Column(String, unique=True, nullable=False)

    field_capacity = Column(Float, nullable=False)
    wilting_point = Column(Float, nullable=False)
