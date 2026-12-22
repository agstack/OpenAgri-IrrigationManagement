"""Database operations on soil moisture readings, grouped in datasets by name."""

from typing import Iterable, List, Optional

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from crud.base import CRUDBase
from models import Dataset as DatasetModel
from schemas import Dataset as DatasetSchema


class CrudDataset(CRUDBase[DatasetModel, DatasetSchema, dict]):
    """Soil moisture readings: save an upload, look up, list and delete datasets."""
    def add_datasets(self, db: Session, readings: List[DatasetSchema], owner: Optional[str] = None) -> int:
        """Saves the readings of one upload, by `owner`, in one transaction: either all of them are saved or none.

        On a database error the session is rolled back and the SQLAlchemyError is raised again.
        """
        db.add_all([
            DatasetModel(owner=owner,
                         dataset_id=reading.dataset_id,
                         date=reading.date,
                         soil_moisture_10=reading.soil_moisture_10,
                         soil_moisture_20=reading.soil_moisture_20,
                         soil_moisture_30=reading.soil_moisture_30,
                         soil_moisture_40=reading.soil_moisture_40,
                         soil_moisture_50=reading.soil_moisture_50,
                         soil_moisture_60=reading.soil_moisture_60,
                         rain=reading.rain,
                         temperature=reading.temperature,
                         humidity=reading.humidity)
            for reading in readings
        ])
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        return len(readings)

    def owners(self, db: Session, dataset_ids: Iterable[str]) -> List[Optional[str]]:
        """The accounts that uploaded readings to these datasets, each once (None for readings stored before
        owners were kept); empty when none of the datasets exists."""
        query = db.query(DatasetModel.owner).filter(DatasetModel.dataset_id.in_(list(dataset_ids))).distinct()
        return [row.owner for row in query.all()]

    def existing_dataset_ids(self, db: Session, dataset_ids: Iterable[str]) -> List[str]:
        """Those of `dataset_ids` that already have readings."""
        query = db.query(DatasetModel.dataset_id).filter(DatasetModel.dataset_id.in_(list(dataset_ids))).distinct()
        return sorted(row.dataset_id for row in query.all())

    def get_datasets(self, db: Session, dataset_id: str):
        """A dataset's readings in time order; readings with the same time in upload order."""
        # In time order; readings with the same time in upload order, so the analysis can keep the
        # one uploaded last.
        return (
            db.query(DatasetModel)
            .filter(DatasetModel.dataset_id == dataset_id)
            .order_by(DatasetModel.date, DatasetModel.id)
            .all()
        )

    def get_all_datasets(self, db: Session):
        """A query for the names of all datasets, each once."""
        return db.query(DatasetModel.dataset_id.distinct().label("dataset_id"))

    def delete_datasets(self, db: Session, dataset_id: str) -> int:
        """Deletes every reading of a dataset; returns how many there were.

        On a database error the session is rolled back and the SQLAlchemyError is raised again.
        """
        try:
            deleted = db.query(DatasetModel).filter_by(dataset_id=dataset_id).delete()
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        return deleted


dataset = CrudDataset(DatasetModel)
