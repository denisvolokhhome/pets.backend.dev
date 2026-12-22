"""saved search alerts and offspring.listed_at

Revision ID: v9w0x1y2z3a4
Revises: u8v9w0x1y2z3
Create Date: 2026-12-20

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = 'v9w0x1y2z3a4'
down_revision: Union[str, Sequence[str], None] = 'u8v9w0x1y2z3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('offsprings', sa.Column('listed_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_offsprings_listed_at', 'offsprings', ['listed_at'])
    # Offspring already on the market count as listed when they were created,
    # i.e. before any alert exists, so no alert announces them.
    op.execute(
        "UPDATE offsprings SET listed_at = created_at "
        "WHERE status = 'Available' AND is_published = true"
    )

    op.create_table(
        'search_alerts',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('latitude', sa.Float(), nullable=False),
        sa.Column('longitude', sa.Float(), nullable=False),
        sa.Column('radius_miles', sa.Integer(), nullable=False),
        sa.Column('zip_code', sa.String(length=10), nullable=True),
        sa.Column('location_label', sa.String(length=120), nullable=True),
        sa.Column('breed_id', sa.Integer(), sa.ForeignKey('breeds.id', ondelete='CASCADE'), nullable=True),
        sa.Column('animal_kind', sa.String(length=10), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('unsubscribed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint('radius_miles > 0 AND radius_miles <= 100', name='ck_search_alerts_radius'),
        sa.CheckConstraint("animal_kind IS NULL OR animal_kind IN ('dog', 'cat')", name='ck_search_alerts_kind'),
    )
    op.create_index('ix_search_alerts_user_id', 'search_alerts', ['user_id'])

    op.create_table(
        'search_alert_deliveries',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('user_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('offspring_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('offsprings.id', ondelete='CASCADE'), nullable=False),
        sa.Column('alert_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('search_alerts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('sent_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('user_id', 'offspring_id', name='uq_search_alert_deliveries_user_offspring'),
    )
    op.create_index('ix_search_alert_deliveries_offspring_id', 'search_alert_deliveries', ['offspring_id'])
    op.create_index('ix_search_alert_deliveries_alert_id', 'search_alert_deliveries', ['alert_id'])


def downgrade() -> None:
    op.drop_table('search_alert_deliveries')
    op.drop_table('search_alerts')
    op.drop_index('ix_offsprings_listed_at', table_name='offsprings')
    op.drop_column('offsprings', 'listed_at')
