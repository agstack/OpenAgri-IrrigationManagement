"""Database operations on stored ETo values, one per location and day."""

import datetime
import logging
from typing import Optional, List

from sqlalchemy import desc
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from crud.base import CRUDBase
from models import Eto, Location
from schemas import EtoCreate, EtoUpdate

logger = logging.getLogger(__name__)


class CrudEto(CRUDBase[Eto, EtoCreate, EtoUpdate]):
    """Stored ETo values: save one or many, and look them up for a period."""
    def create(self, db: Session, obj_in: EtoCreate) -> Optional[Eto]:
        """Saves one day's ETo; None when the location doesn't exist or the database refuses it."""
        obj_in_data = obj_in.model_dump()

        location_db = db.query(Location).filter(Location.id == obj_in.location_id).first()

        if not location_db:
            return None

        db_obj = Eto(**obj_in_data)
        db.add(db_obj)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Couldn't save the ETo of %s for location %s.", obj_in.date, obj_in.location_id)
            return None
        db.refresh(db_obj)

        return db_obj

    def get_calculations(self, db: Session, from_date: datetime.date, to_date: datetime.date, location_id: int):
        """A location's stored ETo values from one day to another, both included, the latest first."""
        return (
            db.query(Eto)
            .filter(Eto.location_id == location_id, Eto.date >= from_date, Eto.date <= to_date)
            .order_by(desc(Eto.date))
            .all()
        )

    def batch_create(self, db: Session, obj_in: List[EtoCreate]) -> Optional[List[Eto]]:
        """Saves many ETo values in one transaction, leaving out those of locations deleted meanwhile.

        None when the database refuses them.
        """
        db_objects = []

        wanted = [x.location_id for x in obj_in]
        location_ids = [row[0] for row in db.query(Location.id).filter(Location.id.in_(wanted)).all()]

        for obj in obj_in:
            # continue instead of db.rollback() because if one locations is removed during the job, due to another
            # api call, doesn't mean the rest of the locations shouldn't have updated eto values
            if obj.location_id not in location_ids:
                continue

            obj_in_data = obj.model_dump()

            db_obj = Eto(**obj_in_data)
            db_objects.append(db_obj)

        db.add_all(db_objects)

        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Couldn't save %s ETo values.", len(db_objects))
            return None

        for obj in db_objects:
            db.refresh(obj)

        return db_objects



eto = CrudEto(Eto)
