from collections.abc import AsyncIterator
from datetime import timedelta

import jwt
from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from .. import db
from ..config import get_settings
from ..models import User
from ..timeutil import UTC, utcnow


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.session() as s:
        yield s


def issue_token(user_id: int) -> str:
    st = get_settings()
    exp = (utcnow() + timedelta(days=st.jwt_days)).replace(tzinfo=UTC)
    return jwt.encode({"uid": user_id, "exp": exp}, st.jwt_secret, algorithm="HS256")


def user_id_from(authorization: str | None) -> int:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "未登录")
    try:
        payload = jwt.decode(authorization[7:], get_settings().jwt_secret, algorithms=["HS256"])
        return int(payload["uid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "登录已失效") from None


async def current_user(
    authorization: str | None = Header(default=None), s: AsyncSession = Depends(get_session)
) -> User:
    user = await s.get(User, user_id_from(authorization))
    if user is None:
        # 账号被合并后旧 token 指向的用户已不存在，让前端重新登录
        raise HTTPException(401, "登录已失效")
    return user
