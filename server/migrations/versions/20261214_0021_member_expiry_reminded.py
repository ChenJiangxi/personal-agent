"""用户表增加会员到期前提醒去重游标 member_expiry_reminded_until。

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-14 19:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0021'
down_revision: str | None = '0020'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('users', sa.Column('member_expiry_reminded_until', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'member_expiry_reminded_until')
