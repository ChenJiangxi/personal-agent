"""附件增加异步媒审状态与 trace_id（支持微信 mediaCheckAsync v2 异步回调屏蔽）。

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-14 17:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0020'
down_revision: str | None = '0019'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('attachments', sa.Column('sec_status', sa.String(16), nullable=False, server_default='pass'))
    op.add_column('attachments', sa.Column('sec_trace_id', sa.String(128), nullable=True))
    op.create_index('ix_attachments_sec_trace_id', 'attachments', ['sec_trace_id'])


def downgrade() -> None:
    op.drop_index('ix_attachments_sec_trace_id', table_name='attachments')
    op.drop_column('attachments', 'sec_trace_id')
    op.drop_column('attachments', 'sec_status')
