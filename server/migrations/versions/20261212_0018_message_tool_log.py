"""助手回复存下这次调过的工具（名字、参数、结果，截短）：带历史时按原来的格式还原。
全链路记录加上输入里命中服务商缓存的 token 数（traces.tokens_cached），看命中率和费用。

历史里只看得到「记下了」「改好了」这些话时，模型学着只说不做：同样 8 句话 6 个用户，48 轮里 25 轮第一次回答
没调工具；还原以后 5 轮（都在第一句，那时还没有历史）。

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-12 01:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0018'
down_revision: str | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('tool_log', sa.JSON(), nullable=True))
    with op.batch_alter_table('traces', schema=None) as batch_op:
        batch_op.add_column(sa.Column('tokens_cached', sa.Integer(), nullable=False, server_default='0'))


def downgrade() -> None:
    with op.batch_alter_table('traces', schema=None) as batch_op:
        batch_op.drop_column('tokens_cached')
    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.drop_column('tool_log')
