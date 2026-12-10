"""Store the built-in soil types' wilting points as shares of the soil volume

Revision ID: 66dedb78a6dc
Revises: 3bcd20b472e3
Create Date: 2026-12-05 12:00:00.000000

The built-in soil types were stored with the wilting point as a share of the field capacity (sand 0.35,
clay 0.60), while the API, the soil-type checks and the analysis read it as a share of the soil volume,
like the field capacity. So 13 of the 14 had a "wilting point" above their field capacity. The texture
classes get the class averages of Rawls, Brakensiek and Saxton (1982); peat and chalk keep their field
capacity, and their wilting point becomes the stored share of it as a share of the volume.

Only rows that still hold the values they were first stored with are changed: a soil type someone has
edited, or added under one of these names, keeps its values. The downgrade puts back only rows that still
hold the values set here.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '66dedb78a6dc'
down_revision: Union[str, None] = '3bcd20b472e3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# soil type: ((field capacity, wilting point) as first stored, (field capacity, wilting point) from now on)
CORRECTIONS = {
    "sand": ((0.12, 0.35), (0.091, 0.033)),
    "loamy_sand": ((0.16, 0.40), (0.125, 0.055)),
    "sandy_loam": ((0.22, 0.45), (0.207, 0.095)),
    "loam": ((0.30, 0.50), (0.270, 0.117)),
    "silt_loam": ((0.32, 0.50), (0.330, 0.133)),
    "silt": ((0.32, 0.50), (0.370, 0.110)),
    "sandy_clay_loam": ((0.34, 0.52), (0.255, 0.148)),
    "clay_loam": ((0.36, 0.55), (0.318, 0.197)),
    "silty_clay_loam": ((0.36, 0.55), (0.366, 0.208)),
    "sandy_clay": ((0.38, 0.58), (0.339, 0.239)),
    "silty_clay": ((0.40, 0.60), (0.387, 0.250)),
    "clay": ((0.45, 0.60), (0.396, 0.272)),
    "peat": ((0.60, 0.40), (0.60, 0.24)),
    "chalk": ((0.18, 0.45), (0.18, 0.081)),
}

_UPDATE = sa.text(
    "UPDATE soil_type_values SET field_capacity = :new_fc, wilting_point = :new_wp "
    "WHERE soil_type = :soil_type AND field_capacity = :old_fc AND wilting_point = :old_wp"
)


def _replace(from_index: int, to_index: int) -> None:
    connection = op.get_bind()
    for soil_type, values in CORRECTIONS.items():
        (old_fc, old_wp), (new_fc, new_wp) = values[from_index], values[to_index]
        connection.execute(_UPDATE, {
            "soil_type": soil_type,
            "old_fc": old_fc, "old_wp": old_wp,
            "new_fc": new_fc, "new_wp": new_wp,
        })


def upgrade() -> None:
    _replace(0, 1)


def downgrade() -> None:
    _replace(1, 0)
