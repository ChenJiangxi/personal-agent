"""会员：到期时间、每天的消息条数、会员卡订单。

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09 01:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('member_until', sa.DateTime(), nullable=True))

    with op.batch_alter_table('usage_daily', schema=None) as batch_op:
        batch_op.add_column(sa.Column('messages', sa.Integer(), nullable=False, server_default='0'))

    op.create_table(
        'pay_orders',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('out_trade_no', sa.String(length=32), nullable=False),
        sa.Column('product_id', sa.String(length=64), nullable=False),
        sa.Column('days', sa.Integer(), nullable=False),
        sa.Column('price', sa.Integer(), nullable=False),
        sa.Column('env', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('wx_order_id', sa.String(length=64), nullable=False),
        sa.Column('paid_at', sa.DateTime(), nullable=True),
        sa.Column('refunded_at', sa.DateTime(), nullable=True),
        sa.Column('checked_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('out_trade_no'),
    )
    with op.batch_alter_table('pay_orders', schema=None) as batch_op:
        batch_op.create_index('ix_pay_orders_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_pay_orders_status', ['status'], unique=False)


def downgrade() -> None:
    op.drop_table('pay_orders')
    with op.batch_alter_table('usage_daily', schema=None) as batch_op:
        batch_op.drop_column('messages')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('member_until')
