"""可靠性：附件随机公开标识、聊天持久去重、录音完整性和隐私同意记录。

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-30 16:20:00
"""

from collections.abc import Sequence
import secrets

import sqlalchemy as sa
from alembic import op


revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('privacy_version', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('privacy_accepted_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('recordings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('expected_parts', sa.Integer(), nullable=True))
    _backfill_recordings(op.get_bind())

    with op.batch_alter_table('attachments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('public_id', sa.String(length=64), nullable=True))
    conn = op.get_bind()
    ids = [row[0] for row in conn.execute(sa.text('SELECT id FROM attachments')).fetchall()]
    for att_id in ids:
        conn.execute(
            sa.text('UPDATE attachments SET public_id = :public_id WHERE id = :id'),
            {'public_id': secrets.token_urlsafe(24), 'id': att_id},
        )
    with op.batch_alter_table('attachments', schema=None) as batch_op:
        batch_op.alter_column('public_id', existing_type=sa.String(length=64), nullable=False)
        batch_op.create_index('ix_attachments_public_id', ['public_id'], unique=True)

    op.create_table(
        'chat_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('client_request_id', sa.String(length=64), nullable=False),
        sa.Column('request_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('events', sa.JSON(), nullable=True),
        sa.Column('user_message_id', sa.Integer(), nullable=True),
        sa.Column('reply_message_id', sa.Integer(), nullable=True),
        sa.Column('error', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'client_request_id'),
    )
    with op.batch_alter_table('chat_requests', schema=None) as batch_op:
        batch_op.create_index('ix_chat_requests_user_id', ['user_id'], unique=False)
        batch_op.create_index('ix_chat_requests_status', ['status'], unique=False)


def _backfill_recordings(conn) -> None:
    """旧录音没有分段编号和应有段数：按已存顺序补编号。旧流程里用户点过完成的（processing / done）
    段数就是已存段数；failed 的不知道是否完整，留空，重试时要用户确认只用已有的段。"""
    recs = sa.table('recordings', sa.column('id', sa.Integer), sa.column('status', sa.String),
                    sa.column('segments', sa.JSON), sa.column('expected_parts', sa.Integer))
    rows = conn.execute(sa.select(recs.c.id, recs.c.status, recs.c.segments)).fetchall()
    for rid, status, segs in rows:
        segs = [dict(x) for x in (segs or []) if isinstance(x, dict)]
        values = {}
        if any(not x.get('ordinal') for x in segs):
            for i, x in enumerate(segs, 1):
                x['ordinal'] = i
            values['segments'] = segs
        if segs and status in ('processing', 'done'):
            values['expected_parts'] = len(segs)
        if values:
            conn.execute(recs.update().where(recs.c.id == rid).values(**values))


def downgrade() -> None:
    op.drop_table('chat_requests')
    with op.batch_alter_table('attachments', schema=None) as batch_op:
        batch_op.drop_index('ix_attachments_public_id')
        batch_op.drop_column('public_id')
    with op.batch_alter_table('recordings', schema=None) as batch_op:
        batch_op.drop_column('expected_parts')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('privacy_accepted_at')
        batch_op.drop_column('privacy_version')
