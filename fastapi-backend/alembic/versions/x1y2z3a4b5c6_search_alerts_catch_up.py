"""create the search alerts schema where v9w0x1y2z3a4 was skipped

Revision ID: x1y2z3a4b5c6
Revises: w0x1y2z3a4b5
Create Date: 2026-12-27

Production got w0x1y2z3a4b5 (support requests) before search alerts were released: on
master that revision follows u8v9w0x1y2z3 directly. Here it follows v9w0x1y2z3a4, so
Alembic takes v9 as applied on such a database and never runs it. Everywhere else
this is a no-op.

When merging master and develop, keep develop's down_revision of w0x1y2z3a4b5.
"""
import importlib.util
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'x1y2z3a4b5c6'
down_revision: Union[str, Sequence[str], None] = 'w0x1y2z3a4b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('search_alerts'):
        return
    path = Path(__file__).with_name('v9w0x1y2z3a4_search_alerts.py')
    spec = importlib.util.spec_from_file_location('search_alerts_migration', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upgrade()


def downgrade() -> None:
    """Nothing to undo: v9w0x1y2z3a4's downgrade drops the schema."""
