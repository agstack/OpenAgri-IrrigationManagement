"""Database operations on locations."""

from typing import List

from sqlalchemy.orm import Session

from crud.base import CRUDBase
from models.location import Location
from schemas import LocationCreate, LocationUpdate


class CrudLocation(CRUDBase[Location, LocationCreate, LocationUpdate]):
    """Locations, with a list of all of them."""
    def get_all(self, db: Session) -> List[Location]:
        """Every location."""
        return db.query(Location).all()


location = CrudLocation(Location)
