"""记忆的来源、范围、使用次数和收起；健康记录（指标、体检单、饮食、用药）；录音纪要；自动化的状态（网页变化）。

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30 02:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base(name: str, *cols) -> None:
    op.create_table(name,
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    *cols,
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table(name, schema=None) as batch_op:
        batch_op.create_index(f'ix_{name}_user_id', ['user_id'], unique=False)


def upgrade() -> None:
    with op.batch_alter_table('memories', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source', sa.String(length=12), nullable=False, server_default='chat'))
        batch_op.add_column(sa.Column('source_text', sa.String(length=200), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('scope_type', sa.String(length=8), nullable=False, server_default=''))
        batch_op.add_column(sa.Column('scope_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('use_count', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('last_used_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('archived_reason', sa.String(length=16), nullable=False, server_default=''))

    with op.batch_alter_table('automations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('state', sa.JSON(), nullable=True))

    _base('health_metrics',
          sa.Column('kind', sa.String(length=12), nullable=False),
          sa.Column('value', sa.Float(), nullable=False),
          sa.Column('value2', sa.Float(), nullable=True),
          sa.Column('measured_at', sa.DateTime(), nullable=False),
          sa.Column('note', sa.String(length=200), nullable=False, server_default=''),
          sa.Column('created_at', sa.DateTime(), nullable=False))
    with op.batch_alter_table('health_metrics', schema=None) as batch_op:
        batch_op.create_index('ix_health_metrics_kind', ['kind'], unique=False)
        batch_op.create_index('ix_health_metrics_measured_at', ['measured_at'], unique=False)
    _base('lab_reports',
          sa.Column('title', sa.String(length=60), nullable=False, server_default=''),
          sa.Column('date', sa.String(length=10), nullable=False, server_default=''),
          sa.Column('attachment_id', sa.Integer(), nullable=True),
          sa.Column('items', sa.JSON(), nullable=True),
          sa.Column('summary', sa.Text(), nullable=False, server_default=''),
          sa.Column('created_at', sa.DateTime(), nullable=False))
    _base('meals',
          sa.Column('meal', sa.String(length=10), nullable=False, server_default='snack'),
          sa.Column('items', sa.JSON(), nullable=True),
          sa.Column('kcal', sa.Integer(), nullable=False, server_default='0'),
          sa.Column('attachment_id', sa.Integer(), nullable=True),
          sa.Column('eaten_at', sa.DateTime(), nullable=False),
          sa.Column('created_at', sa.DateTime(), nullable=False))
    with op.batch_alter_table('meals', schema=None) as batch_op:
        batch_op.create_index('ix_meals_eaten_at', ['eaten_at'], unique=False)
    _base('medications',
          sa.Column('name', sa.String(length=40), nullable=False),
          sa.Column('dose', sa.String(length=40), nullable=False, server_default=''),
          sa.Column('times', sa.JSON(), nullable=True),
          sa.Column('reminder_ids', sa.JSON(), nullable=True),
          sa.Column('active', sa.Boolean(), nullable=False, server_default=sa.true()),
          sa.Column('note', sa.String(length=200), nullable=False, server_default=''),
          sa.Column('created_at', sa.DateTime(), nullable=False))
    _base('recordings',
          sa.Column('title', sa.String(length=60), nullable=False, server_default=''),
          sa.Column('status', sa.String(length=12), nullable=False, server_default='recording'),
          sa.Column('segments', sa.JSON(), nullable=True),
          sa.Column('seconds', sa.Integer(), nullable=False, server_default='0'),
          sa.Column('transcript', sa.Text(), nullable=False, server_default=''),
          sa.Column('summary', sa.JSON(), nullable=True),
          sa.Column('doc_id', sa.Integer(), nullable=True),
          sa.Column('error', sa.String(length=200), nullable=False, server_default=''),
          sa.Column('created_at', sa.DateTime(), nullable=False),
          sa.Column('finished_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('recordings', schema=None) as batch_op:
        batch_op.create_index('ix_recordings_status', ['status'], unique=False)


def downgrade() -> None:
    for t in ('recordings', 'medications', 'meals', 'lab_reports', 'health_metrics'):
        op.drop_table(t)
    with op.batch_alter_table('automations', schema=None) as batch_op:
        batch_op.drop_column('state')
    with op.batch_alter_table('memories', schema=None) as batch_op:
        for c in ('archived_reason', 'last_used_at', 'use_count', 'scope_id', 'scope_type', 'source_text', 'source'):
            batch_op.drop_column(c)
