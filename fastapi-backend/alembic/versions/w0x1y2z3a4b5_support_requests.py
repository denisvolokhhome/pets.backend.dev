"""support requests (Contact support conversations)

Revision ID: w0x1y2z3a4b5
Revises: v9w0x1y2z3a4
Create Date: 2026-12-27

The "Breedly Support" system user is not created here: support_service creates it
together with the first support request.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = 'w0x1y2z3a4b5'
down_revision: Union[str, Sequence[str], None] = 'v9w0x1y2z3a4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'support_requests',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('request_number', sa.String(length=20), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('thread_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('category', sa.String(length=50), nullable=True),
        sa.Column('subject', sa.String(length=200), nullable=True),
        sa.Column('status', sa.String(length=10), server_default='open', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('request_number', name='support_requests_request_number_key'),
        sa.UniqueConstraint('thread_id', name='support_requests_thread_id_key'),
        sa.CheckConstraint("status IN ('open', 'closed')", name='ck_support_requests_status'),
    )
    op.create_index('ix_support_requests_user_id', 'support_requests', ['user_id'])
    op.create_index('ix_support_requests_status_updated_at', 'support_requests', ['status', 'updated_at'])


def downgrade() -> None:
    op.drop_table('support_requests')
