"""记忆加检索词（keywords）：写入时便宜模型配上以后可能用来问到它的说法，没有向量服务也能按意思找回。
已有的记忆夜里补上。

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-11 01:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0016'
down_revision: str | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('memories', schema=None) as batch_op:
        batch_op.add_column(sa.Column('keywords', sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('memories', schema=None) as batch_op:
        batch_op.drop_column('keywords')
