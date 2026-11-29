"""工具调用记录；自动化和它的运行记录；后台任务的分头查；邮箱给自动化单独记位置。

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 23:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0006'
down_revision: str | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('automations',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=60), nullable=False),
    sa.Column('trigger', sa.JSON(), nullable=False),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('tools', sa.JSON(), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('next_at', sa.DateTime(), nullable=True),
    sa.Column('runs', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_automations_user_id_users', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name='pk_automations')
    )
    with op.batch_alter_table('automations', schema=None) as batch_op:
        batch_op.create_index('ix_automations_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_automations_next_at', ['next_at'], unique=False)

    op.create_table('automation_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('automation_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False, server_default='queued'),
    sa.Column('trigger_text', sa.String(length=200), nullable=False, server_default=''),
    sa.Column('payload', sa.JSON(), nullable=True),
    sa.Column('dedupe', sa.String(length=120), nullable=False, server_default=''),
    sa.Column('summary', sa.Text(), nullable=False, server_default=''),
    sa.Column('actions', sa.JSON(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['automation_id'], ['automations.id'], name='fk_automation_runs_automation_id_automations', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_automation_runs_user_id_users', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name='pk_automation_runs')
    )
    with op.batch_alter_table('automation_runs', schema=None) as batch_op:
        batch_op.create_index('ix_automation_runs_automation_id', ['automation_id'], unique=False)
        batch_op.create_index('ix_automation_runs_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_automation_runs_status', ['status'], unique=False)
        batch_op.create_index('ix_automation_runs_created_at', ['created_at'], unique=False)

    op.create_table('tool_calls',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('ok', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column('ms', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_tool_calls_user_id_users', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name='pk_tool_calls')
    )
    with op.batch_alter_table('tool_calls', schema=None) as batch_op:
        batch_op.create_index('ix_tool_calls_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_tool_calls_created_at', ['created_at'], unique=False)

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('plan', sa.JSON(), nullable=True))

    with op.batch_alter_table('mail_accounts', schema=None) as batch_op:
        batch_op.add_column(sa.Column('auto_seen_uid', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('auto_checked_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('mail_accounts', schema=None) as batch_op:
        batch_op.drop_column('auto_checked_at')
        batch_op.drop_column('auto_seen_uid')

    with op.batch_alter_table('tasks', schema=None) as batch_op:
        batch_op.drop_column('plan')

    op.drop_table('tool_calls')
    op.drop_table('automation_runs')
    op.drop_table('automations')
