"""The database operations of each model, as ready-made objects (user, location, eto, dataset)."""

from .crud_user import user
from .location import location
from .eto import eto
from .dataset_operations import dataset

__all__ = ["user", "location", "eto", "dataset"]

