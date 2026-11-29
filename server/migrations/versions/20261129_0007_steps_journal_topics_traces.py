"""微信运动步数、日记、关注的话题、全链路记录；人的电话和地址；用户的运动、复盘设置。

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-29 23:50:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('step_days',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.String(length=10), nullable=False),
    sa.Column('steps', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'day')
    )
    with op.batch_alter_table('step_days', schema=None) as batch_op:
        batch_op.create_index('ix_step_days_user_id', ['user_id'], unique=False)

    op.create_table('journal_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.String(length=10), nullable=False),
    sa.Column('mood', sa.Integer(), nullable=True),
    sa.Column('text', sa.Text(), nullable=False, server_default=''),
    sa.Column('highlights', sa.JSON(), nullable=True),
    sa.Column('source', sa.String(length=8), nullable=False, server_default='chat'),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'day')
    )
    with op.batch_alter_table('journal_entries', schema=None) as batch_op:
        batch_op.create_index('ix_journal_entries_user_id', ['user_id'], unique=False)

    op.create_table('topics',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=40), nullable=False),
    sa.Column('query', sa.String(length=200), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('latest', sa.JSON(), nullable=True),
    sa.Column('seen_urls', sa.JSON(), nullable=True),
    sa.Column('last_run_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('topics', schema=None) as batch_op:
        batch_op.create_index('ix_topics_user_id', ['user_id'], unique=False)

    op.create_table('traces',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False, server_default=''),
    sa.Column('status', sa.String(length=8), nullable=False, server_default='ok'),
    sa.Column('error', sa.String(length=300), nullable=False, server_default=''),
    sa.Column('started_at', sa.DateTime(), nullable=False),
    sa.Column('ms', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('llm_calls', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('tool_calls', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('tokens_in', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('tokens_out', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('fallback_used', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('traces', schema=None) as batch_op:
        batch_op.create_index('ix_traces_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_traces_kind', ['kind'], unique=False)
        batch_op.create_index('ix_traces_started_at', ['started_at'], unique=False)

    op.create_table('trace_spans',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('trace_id', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('provider', sa.String(length=16), nullable=False, server_default=''),
    sa.Column('ok', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('ms', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('tokens_in', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('tokens_out', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('detail', sa.String(length=300), nullable=False, server_default=''),
    sa.Column('offset_ms', sa.Integer(), nullable=False, server_default='0'),
    sa.ForeignKeyConstraint(['trace_id'], ['traces.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('trace_spans', schema=None) as batch_op:
        batch_op.create_index('ix_trace_spans_trace_id', ['trace_id'], unique=False)

    with op.batch_alter_table('people', schema=None) as batch_op:
        batch_op.add_column(sa.Column('phone', sa.String(length=32), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('address', sa.String(length=200), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('lat', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('lon', sa.Float(), nullable=True))

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('werun', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('werun_synced_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('step_goal', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('reflection_enabled', sa.Boolean(), nullable=False, server_default=sa.true()))
        batch_op.add_column(sa.Column('reflection_time', sa.String(length=5), nullable=False, server_default='21:30'))
        batch_op.add_column(sa.Column('last_reflection_on', sa.String(length=10), nullable=True))
        batch_op.add_column(sa.Column('reflection_sent_on', sa.String(length=10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        for c in ('reflection_sent_on', 'last_reflection_on', 'reflection_time', 'reflection_enabled', 'step_goal', 'werun_synced_at', 'werun'):
            batch_op.drop_column(c)
    with op.batch_alter_table('people', schema=None) as batch_op:
        for c in ('lon', 'lat', 'address', 'phone'):
            batch_op.drop_column(c)
    op.drop_table('trace_spans')
    op.drop_table('traces')
    op.drop_table('topics')
    op.drop_table('journal_entries')
    op.drop_table('step_days')
