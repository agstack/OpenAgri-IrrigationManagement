"""Database operations shared by the models: get, list, create, update and delete."""

import logging
from typing import Any, Dict, Generic, List, Optional, Type, TypeVar, Union

from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from pydantic import BaseModel

from db.base_class import Base

ModelType = TypeVar("ModelType", bound=Base)
CreateSchemaType = TypeVar("CreateSchemaType", bound=BaseModel)
UpdateSchemaType = TypeVar("UpdateSchemaType", bound=BaseModel)

logger = logging.getLogger(__name__)


class CRUDBase(Generic[ModelType, CreateSchemaType, UpdateSchemaType]):
    """Create, read, update and delete for one model; a failed write is rolled back and logged."""
    def __init__(self, model: Type[ModelType]):
        """CRUD object with default methods to Create, Read, Update, Delete (CRUD).

        **Parameters**

        * `model`: A SQLAlchemy model class
        """
        self.model = model

    def _commit(self, db: Session, action: str) -> bool:
        # A failed commit leaves the session unusable until it is rolled back.
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Couldn't %s a %s in the database.", action, self.model.__name__)
            return False
        return True

    def get(self, db: Session, id: Any) -> Optional[ModelType]:
        """The row with this id, or None."""
        return db.query(self.model).filter(self.model.id == id).first()

    def get_multi(
        self, db: Session, skip: int = 0, limit: int = 100
    ) -> List[ModelType]:
        """Up to `limit` rows, after skipping `skip`."""
        return db.query(self.model).offset(skip).limit(limit).all()

    def create(self, db: Session, obj_in: CreateSchemaType) -> Optional[ModelType]:
        """Saves a new row from a schema; None when the database refuses it."""
        obj_in_data = jsonable_encoder(obj_in)
        db_obj = self.model(**obj_in_data)  # type: ignore
        db.add(db_obj)
        if not self._commit(db, "save"):
            return None
        db.refresh(db_obj)
        return db_obj

    def update(
        self,
        db: Session,
        db_obj: ModelType,
        obj_in: Union[UpdateSchemaType, Dict[str, Any]]
    ) -> Optional[ModelType]:
        """Changes the given fields of a row; None when the database refuses it."""
        obj_data = jsonable_encoder(db_obj)
        update_data = obj_in if isinstance(obj_in, dict) else obj_in.model_dump(exclude_unset=True)
        for field in obj_data:
            if field in update_data:
                setattr(db_obj, field, update_data[field])
        db.add(db_obj)
        if not self._commit(db, "update"):
            return None
        db.refresh(db_obj)
        return db_obj

    def remove(self, db: Session, id: int) -> Optional[ModelType]:
        """Deletes the row with this id and returns it; None when the database refuses it."""
        obj = db.query(self.model).get(id)
        db.delete(obj)
        if not self._commit(db, "delete"):
            return None
        return obj
