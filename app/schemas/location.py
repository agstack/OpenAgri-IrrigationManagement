"""Schemas of locations."""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict

class NewLocationWKT(BaseModel):
    """A parcel boundary in WKT, longitude before latitude; its centre becomes the location."""
    coordinates: str

class LocationCreate(BaseModel):
    """A location to store: latitude and longitude, and the account adding it."""
    latitude: float
    longitude: float
    owner: Optional[str] = None

class LocationUpdate(BaseModel):
    """A change to a location (none are changed; needed by the shared database operations)."""
    pass

class LocationDB(BaseModel):
    """A stored location, with its id."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    latitude: float
    longitude: float
    owner: Optional[str] = None

class LocationsDB(BaseModel):
    """Every stored location."""
    locations: List[LocationDB]
