"""称呼、开始前先叫一次、服务号上手教程。

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09 22:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0011'
down_revision: str | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('user_title', sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column('oa_tutorial', sa.Integer(), nullable=False, server_default='0'))

    with op.batch_alter_table('reminders', schema=None) as batch_op:
        batch_op.add_column(sa.Column('lead_min', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('lead_note', sa.String(length=200), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('lead_sent_for', sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('reminders', schema=None) as batch_op:
        batch_op.drop_column('lead_sent_for')
        batch_op.drop_column('lead_note')
        batch_op.drop_column('lead_min')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('oa_tutorial')
        batch_op.drop_column('user_title')
