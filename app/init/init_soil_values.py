"""Adding the built-in soil types to the database at start-up."""

from models import SoilTypeValues

from core.config import SOIL_WILTING_POINTS
from db.session import SessionLocal


def insert_soil_values_into_db():
    """Inserts default WP values into DB only if missing."""
    db = SessionLocal()

    try:
        existing = {row.soil_type for row in db.query(SoilTypeValues.soil_type)}
        db.add_all([
            SoilTypeValues(soil_type=soil_type, field_capacity=fc, wilting_point=wp)
            for soil_type, (fc, wp) in SOIL_WILTING_POINTS.items()
            if soil_type not in existing
        ])
        db.commit()
    finally:
        db.close()
