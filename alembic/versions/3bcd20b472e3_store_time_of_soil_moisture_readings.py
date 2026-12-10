"""Store the time of day of soil moisture readings

Revision ID: 3bcd20b472e3
Revises: 770da62b5162
Create Date: 2026-12-04 12:00:00.000000

dataset.date was a DATE, so the time of each reading was dropped on upload: all readings of a day got
the same date and the analysis could only use one of them. The column becomes a TIMESTAMP (without time
zone). Rows already stored keep their date, at midnight; no row is changed or removed. Their time of
day was never stored, so it can't be recovered: datasets uploaded before this revision still have one
reading time per day and need to be uploaded again to be analysed hour by hour.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3bcd20b472e3'
down_revision: Union[str, None] = '770da62b5162'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # A date converts to that date at 00:00:00, so every existing value is kept.
    op.alter_column(
        'dataset',
        'date',
        existing_type=sa.Date(),
        type_=sa.DateTime(),
        existing_nullable=True,
        postgresql_using='"date"::timestamp without time zone',
    )


def downgrade() -> None:
    # Drops the time of day again: readings of the same day end up with the same date.
    op.alter_column(
        'dataset',
        'date',
        existing_type=sa.DateTime(),
        type_=sa.Date(),
        existing_nullable=True,
        postgresql_using='"date"::date',
    )
