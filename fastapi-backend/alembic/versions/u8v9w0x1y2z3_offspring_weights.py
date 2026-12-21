"""offspring weight log (batch weighing of a litter)

Revision ID: u8v9w0x1y2z3
Revises: t7u8v9w0x1y2
Create Date: 2026-12-20

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = 'u8v9w0x1y2z3'
down_revision: Union[str, Sequence[str], None] = 't7u8v9w0x1y2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'offspring_weights',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('offspring_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('offsprings.id', ondelete='CASCADE'), nullable=False),
        sa.Column('breeding_id', sa.Integer(), sa.ForeignKey('breedings.id', ondelete='CASCADE'), nullable=False),
        sa.Column('weighing_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('weight', sa.Numeric(10, 3), nullable=False),
        sa.Column('unit', sa.String(length=2), nullable=False),
        sa.Column('measured_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_by_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint('weight > 0', name='ck_offspring_weights_positive'),
        sa.CheckConstraint("unit IN ('g', 'kg', 'oz', 'lb')", name='ck_offspring_weights_unit'),
        sa.UniqueConstraint('weighing_id', 'offspring_id', name='uq_offspring_weights_weighing_offspring'),
    )
    op.create_index('ix_offspring_weights_weighing_id', 'offspring_weights', ['weighing_id'])
    op.create_index('ix_offspring_weights_offspring_measured', 'offspring_weights', ['offspring_id', 'measured_at'])
    op.create_index('ix_offspring_weights_breeding_measured', 'offspring_weights', ['breeding_id', 'measured_at'])


def downgrade() -> None:
    op.drop_table('offspring_weights')
