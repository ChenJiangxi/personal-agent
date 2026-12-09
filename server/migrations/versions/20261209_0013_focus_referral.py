"""专注记录、邀请码。

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-10 00:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0013'
down_revision: str | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ref_code', sa.String(length=12), nullable=True))
        batch_op.add_column(sa.Column('referred_by', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('referral_rewarded', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.create_unique_constraint('uq_users_ref_code', ['ref_code'])
        batch_op.create_index(batch_op.f('ix_users_referred_by'), ['referred_by'], unique=False)

    op.create_table(
        'focus_sessions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('planned_min', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.Column('actual_min', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='running'),
        sa.Column('reminder_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['item_id'], ['list_items.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('focus_sessions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_focus_sessions_user_id'), ['user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_focus_sessions_started_at'), ['started_at'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('focus_sessions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_focus_sessions_started_at'))
        batch_op.drop_index(batch_op.f('ix_focus_sessions_user_id'))
    op.drop_table('focus_sessions')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_referred_by'))
        batch_op.drop_constraint('uq_users_ref_code', type_='unique')
        batch_op.drop_column('referral_rewarded')
        batch_op.drop_column('referred_by')
        batch_op.drop_column('ref_code')
