"""记忆加两套时间里「现实中」的那一套：什么时候开始成立（valid_from）、什么时候不再成立（invalid_at）。
记下的时间仍是 observed_at / created_at。新说法和旧说法矛盾时，旧的标成不再成立，不删。

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-11 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('memories', schema=None) as batch_op:
        batch_op.add_column(sa.Column('valid_from', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('invalid_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('memories', schema=None) as batch_op:
        batch_op.drop_column('invalid_at')
        batch_op.drop_column('valid_from')
