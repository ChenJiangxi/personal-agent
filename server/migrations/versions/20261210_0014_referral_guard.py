"""邀请防刷（邀请人奖励次数、领过奖励的微信号哈希、referred_by 外键），老服务号用户不再弹上手教程。

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-10 02:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0014'
down_revision: str | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('referral_count', sa.Integer(), nullable=False, server_default='0'))
        batch_op.create_foreign_key('fk_users_referred_by_users', 'users', ['referred_by'], ['id'], ondelete='SET NULL')

    op.create_table(
        'referral_claims',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('wx_hash', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('wx_hash'),
    )
    # 上手教程上线前就在用服务号的人，不再弹「带柴上岗」（想看可以点菜单或发这几个字）
    op.execute("UPDATE users SET oa_tutorial = 9 WHERE oa_openid IS NOT NULL AND oa_tutorial = 0")


def downgrade() -> None:
    op.drop_table('referral_claims')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint('fk_users_referred_by_users', type_='foreignkey')
        batch_op.drop_column('referral_count')
