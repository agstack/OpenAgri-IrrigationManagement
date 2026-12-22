"""Soil moisture datasets: upload, list, delete and analyse readings.

Also the soil types and depth weights the analysis uses.
"""

import logging
import uuid

from typing import Annotated, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api import deps
from models import Dataset, SoilTypeValues
from schemas import Dataset as DatasetScheme
from schemas import DatasetUpload
from schemas import WeightScheme
from schemas import Message
from schemas import SoilTypeCreate, SoilTypeUpdate, SoilTypeValuesScheme
from schemas import wilting_point_problem
from crud import dataset as crud_dataset

from utils import calculate_soil_analysis_metrics, calculate_irrigation_datapoints

from utils import jsonld_get_dataset, jsonld_analyse_soil_moisture

from core.config import settings


router = APIRouter()

logger = logging.getLogger(__name__)


def _soil_limits(db: Session, soil: Optional[uuid.UUID]) -> Tuple[Optional[float], Optional[float]]:
    # (field capacity, wilting point) of the chosen soil type, or (None, None) without one.
    if not soil:
        return None, None

    query_row = db.query(SoilTypeValues).filter(SoilTypeValues.id == soil).first()
    if query_row is None:
        raise HTTPException(status_code=404, detail="Soil type not found")

    return query_row.field_capacity, query_row.wilting_point


@router.post("/weights/", response_model=Message, dependencies=[Depends(deps.get_jwt)])
async def set_weights(
        weight_scheme: WeightScheme
):
    """Sets the weights for soil analysis."""
    new_weights = {
        10: weight_scheme.val_10,
        20: weight_scheme.val_20,
        30: weight_scheme.val_30,
        40: weight_scheme.val_40,
        50: weight_scheme.val_50,
        60: weight_scheme.val_60,
    }

    settings.GLOBAL_WEIGHTS.clear()
    settings.GLOBAL_WEIGHTS.update(new_weights)

    return Message(message="Successfully uploaded weights per depths")


@router.get("/weights/", response_model=WeightScheme, dependencies=[Depends(deps.get_jwt)])
async def get_weights() -> WeightScheme:
    """Gets the weights for soil analysis."""
    weights_for_response = {str(k): v for k, v in settings.GLOBAL_WEIGHTS.items()}

    return WeightScheme.model_validate(weights_for_response)


@router.get("/", dependencies=[Depends(deps.get_jwt)])
def get_all_datasets_ids(
        db: Annotated[Session, Depends(deps.get_db)]
) -> list[str]:
    """Returns the names of all datasets."""
    db_ids = crud_dataset.get_all_datasets(db)
    return [row.dataset_id for row in db_ids.all()]


@router.post("/", dependencies=[Depends(deps.get_jwt)], response_model=Message)
def upload_dataset(
        dataset: list[DatasetUpload],
        db: Annotated[Session, Depends(deps.get_db)],
        account: Annotated[deps.Account, Depends(deps.get_account)],
        append: bool = False
):
    """Uploads soil moisture readings; each one names its dataset in dataset_id.

    - Dataset names: 1 to 64 letters, digits, spaces, "_" or "-" (trimmed); not "weights",
      "soil-types" or "soil-moisture".
    - Every value is required: soil moisture and humidity 0-100 %, rain 0 or more, temperature
      -90 to 70 °C.
    - A dataset that already exists gets 409 and nothing is saved, so a name that is taken, or a
      retry of an upload that did arrive, can't mix readings into it. Send append=true to add
      the readings to the existing dataset on purpose; only the account that uploaded it, or a
      platform admin, may (403 otherwise).
    - All readings are saved in one transaction: all of them or none.
    """
    if not dataset:
        raise HTTPException(status_code=422, detail="The upload has no readings.")

    names = {reading.dataset_id for reading in dataset}
    if not append:
        taken = crud_dataset.existing_dataset_ids(db, names)
        if taken:
            names = ", ".join("'{}'".format(name) for name in taken)
            raise HTTPException(
                status_code=409,
                detail="A dataset called {} already exists, so nothing was saved. Choose another name, or add"
                       " the readings to the existing dataset on purpose (append=true).".format(names)
            )
    elif any(not account.may_change(owner) for owner in crud_dataset.owners(db, names)):
        raise HTTPException(
            status_code=403,
            detail="Only the account that uploaded this dataset, or a platform admin, can add to it."
        )

    try:
        saved = crud_dataset.add_datasets(db, dataset, owner=account.username)
    except SQLAlchemyError as error:
        logger.exception("Couldn't save an upload of %s readings.", len(dataset))
        raise HTTPException(
            status_code=500,
            detail="A database error occurred; nothing was saved. Please try again."
        ) from error

    return Message(message="Successfully uploaded {} readings".format(saved))


@router.get("/soil-types/", response_model=List[SoilTypeValuesScheme], dependencies=[Depends(deps.get_jwt)])
def get_soil_types(
        db: Annotated[Session, Depends(deps.get_db)]
):
    """Returns a list of all available soil types, including their id.

    Used to populate dropdowns in the frontend.
    """
    return db.query(SoilTypeValues).all()


@router.get("/soil-types/{soil_type_id}/", response_model=SoilTypeValuesScheme, dependencies=[Depends(deps.get_jwt)])
def get_soil_type(
        soil_type_id: uuid.UUID,
        db: Annotated[Session, Depends(deps.get_db)]
):
    """Returns a single soil type by id."""
    query_row = db.query(SoilTypeValues).filter(SoilTypeValues.id == soil_type_id).first()
    if query_row is None:
        raise HTTPException(status_code=404, detail=f"Soil type with id '{soil_type_id}' not found")

    return query_row


@router.post("/soil-types/", response_model=Message, dependencies=[Depends(deps.get_jwt)])
def create_soil_type(
        soil_type_in: SoilTypeCreate,
        db: Annotated[Session, Depends(deps.get_db)]
):
    """Adds a new soil type with its field capacity and wilting point values.

    Rejects the request if the soil type already exists.
    """
    exists = db.query(SoilTypeValues).filter(SoilTypeValues.soil_type == soil_type_in.soil_type).first()
    if exists:
        raise HTTPException(status_code=409, detail=f"Soil type '{soil_type_in.soil_type}' already exists")

    db_obj = SoilTypeValues(
        soil_type=soil_type_in.soil_type,
        field_capacity=soil_type_in.field_capacity,
        wilting_point=soil_type_in.wilting_point
    )
    db.add(db_obj)
    db.commit()

    return Message(message=f"Soil type '{soil_type_in.soil_type}' successfully added")


@router.put("/soil-types/{soil_type_id}/", response_model=Message, dependencies=[Depends(deps.get_jwt)])
def update_soil_type(
        soil_type_id: uuid.UUID,
        soil_type_in: SoilTypeUpdate,
        db: Annotated[Session, Depends(deps.get_db)]
):
    """Updates a soil type's name and/or field capacity/wilting point values.

    All fields are optional - only the provided ones are changed.
    """
    query_row = db.query(SoilTypeValues).filter(SoilTypeValues.id == soil_type_id).first()
    if query_row is None:
        raise HTTPException(status_code=404, detail=f"Soil type with id '{soil_type_id}' not found")

    update_data = soil_type_in.model_dump(exclude_unset=True)

    # The wilting point must stay below the field capacity, compared with the stored value of
    # whichever isn't sent. Values saved before this check that break it don't block other edits
    # (e.g. a rename) as long as both are kept, as in the dashboard.
    field_capacity = update_data.get("field_capacity", query_row.field_capacity)
    wilting_point = update_data.get("wilting_point", query_row.wilting_point)
    if (field_capacity, wilting_point) != (query_row.field_capacity, query_row.wilting_point):
        problem = wilting_point_problem(field_capacity, wilting_point)
        if problem:
            raise HTTPException(status_code=422, detail=problem)

    new_soil_type = update_data.pop("soil_type", None)
    if new_soil_type is not None and new_soil_type != query_row.soil_type:
        exists = db.query(SoilTypeValues).filter(SoilTypeValues.soil_type == new_soil_type).first()
        if exists:
            raise HTTPException(status_code=409, detail=f"Soil type '{new_soil_type}' already exists")
        query_row.soil_type = new_soil_type

    for key, value in update_data.items():
        setattr(query_row, key, value)

    db.commit()

    return Message(message=f"Soil type '{query_row.soil_type}' successfully updated")


@router.delete("/soil-types/{soil_type_id}/", response_model=Message, dependencies=[Depends(deps.get_jwt)])
def delete_soil_type(
        soil_type_id: uuid.UUID,
        db: Annotated[Session, Depends(deps.get_db)]
):
    """Deletes a soil type by id."""
    query_row = db.query(SoilTypeValues).filter(SoilTypeValues.id == soil_type_id).first()
    if query_row is None:
        raise HTTPException(status_code=404, detail=f"Soil type with id '{soil_type_id}' not found")

    deleted_name = query_row.soil_type
    db.delete(query_row)
    db.commit()

    return Message(message=f"Soil type '{deleted_name}' successfully deleted")


@router.get("/{dataset_id}/", dependencies=[Depends(deps.get_jwt)])
def get_dataset(
        dataset_id: str,
        db: Annotated[Session, Depends(deps.get_db)],
        formatting: Literal["JSON", "JSON-LD"] = "JSON-LD"
):
    """Returns a dataset's readings in time order, as JSON-LD (the default) or as plain JSON."""
    db_dataset = crud_dataset.get_datasets(db, dataset_id)
    if not db_dataset:
        raise HTTPException(status_code=404, detail="No datasets with that id")

    if formatting == "JSON":
        return db_dataset

    return jsonld_get_dataset(db_dataset)


@router.delete("/{dataset_id}/", dependencies=[Depends(deps.get_jwt)], response_model=Message)
def remove_dataset(
        dataset_id: str,
        db: Annotated[Session, Depends(deps.get_db)],
        account: Annotated[deps.Account, Depends(deps.get_account)]
):
    """Deletes a dataset and all its readings: only the account that uploaded it, or a platform admin (403 otherwise)."""
    owners = crud_dataset.owners(db, [dataset_id])
    if owners and any(not account.may_change(owner) for owner in owners):
        raise HTTPException(
            status_code=403,
            detail="Only the account that uploaded this dataset, or a platform admin, can delete it."
        )
    try:
        deleted = crud_dataset.delete_datasets(db, dataset_id)
    except SQLAlchemyError as error:
        logger.exception("Couldn't delete dataset %s.", dataset_id)
        raise HTTPException(status_code=400, detail="Could not delete dataset") from error

    if deleted == 0:
        raise HTTPException(status_code=400, detail="No dataset with given id")

    return Message(message="Successfully deleted")


@router.get("/{dataset_id}/analysis/", dependencies=[Depends(deps.get_jwt)])
def analyse_soil_moisture(
        dataset_id: str,
        db: Annotated[Session, Depends(deps.get_db)],
        soil: Optional[uuid.UUID] = None,
        formatting: Literal["JSON", "JSON-LD"] = "JSON-LD"
):
    """Analyses a dataset's soil moisture.

    Finds irrigation and rain events, field capacity, the stress level and the days the soil was too wet or too
    dry. With `soil`, the soil type's field capacity and wilting point are used where the readings can't give them.
    """
    dataset: list[Dataset] = crud_dataset.get_datasets(db, dataset_id)
    dataset = [DatasetScheme(**data_part.__dict__) for data_part in dataset]

    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    field_capacity, wilting_point = _soil_limits(db, soil)

    result = calculate_soil_analysis_metrics(dataset, field_capacity, wilting_point)

    if formatting == "JSON":
        return result

    return jsonld_analyse_soil_moisture(result)


@router.get("/{dataset_id}/irrigation-datapoints/", dependencies=[Depends(deps.get_jwt)])
def get_irrigation_datapoints(
        dataset_id: str,
        db: Annotated[Session, Depends(deps.get_db)],
        soil: Optional[uuid.UUID] = None
):
    """Returns high dose irrigation datapoints for easier charts representation."""
    dataset: list[Dataset] = crud_dataset.get_datasets(db, dataset_id)
    dataset = [DatasetScheme(**data_part.__dict__) for data_part in dataset]

    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    field_capacity, wilting_point = _soil_limits(db, soil)

    return calculate_irrigation_datapoints(dataset, field_capacity, wilting_point)

