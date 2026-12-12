"""产品指标事件（product_events）：只记谁、哪一类、什么时候，不存内容。app/stats.py 汇总上线后要看的五个数。

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-13 01:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0019'
down_revision: str | None = '0018'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'product_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(32), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_product_events_user_id', 'product_events', ['user_id'])
    op.create_index('ix_product_events_kind', 'product_events', ['kind'])
    op.create_index('ix_product_events_created_at', 'product_events', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_product_events_created_at', table_name='product_events')
    op.drop_index('ix_product_events_kind', table_name='product_events')
    op.drop_index('ix_product_events_user_id', table_name='product_events')
    op.drop_table('product_events')
