"""One ETo row per location and day; who added each location and soil moisture reading.

Revision ID: c9d1e2f3a4b5
Revises: 66dedb78a6dc
Create Date: 2026-12-22 22:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9d1e2f3a4b5'
down_revision: Union[str, None] = '66dedb78a6dc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Days stored twice for a location (two writers, no constraint): the first row of each is kept.
    op.execute("DELETE FROM eto a USING eto b WHERE a.location_id = b.location_id AND a.date = b.date AND a.id > b.id")
    # A NaN from Open-Meteo, once stored, made the calculations endpoint fail for good.
    op.execute("DELETE FROM eto WHERE value = 'NaN'::float8")
    op.create_unique_constraint('uq_eto_location_date', 'eto', ['location_id', 'date'])
    # The account that added a location or a reading; only it, or a platform admin, may delete them (rows from
    # before have none and stay open to every account).
    op.add_column('location', sa.Column('owner', sa.String(), nullable=True))
    op.add_column('dataset', sa.Column('owner', sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column('dataset', 'owner')
    op.drop_column('location', 'owner')
    op.drop_constraint('uq_eto_location_date', 'eto', type_='unique')
