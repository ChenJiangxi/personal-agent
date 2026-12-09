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
    """token 里带签发时间（iat）：注销后编号可能被新用户复用，旧 token 签发得比新账号创建早，校验时拒掉。"""
    st = get_settings()
    now = utcnow().replace(tzinfo=UTC)
    exp = now + timedelta(days=st.jwt_days)
    return jwt.encode({"uid": user_id, "iat": int(now.timestamp()), "exp": exp}, st.jwt_secret, algorithm="HS256")


def claims_from(authorization: str | None) -> tuple[int, int]:
    """返回 (用户编号, 签发时间)。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "未登录")
    try:
        payload = jwt.decode(authorization[7:], get_settings().jwt_secret, algorithms=["HS256"],
                             options={"require": ["iat", "exp"]})
        return int(payload["uid"]), int(payload["iat"])
    except (jwt.PyJWTError, KeyError, ValueError, TypeError):
        raise HTTPException(401, "登录已失效") from None


async def current_user_id(authorization: str | None = Header(default=None)) -> int:
    """只要用户编号的接口（流式聊天）：用一个短会话核对完就把连接还回去，
    不像 current_user 那样在整个流式响应期间占着一个数据库连接。"""
    uid, iat = claims_from(authorization)
    async with db.session() as s:
        user = await s.get(User, uid)
        ok = user is not None and iat >= int(user.created_at.replace(tzinfo=UTC).timestamp()) - 5
    if not ok:
        raise HTTPException(401, "登录已失效")
    return uid


async def current_user(
    authorization: str | None = Header(default=None), s: AsyncSession = Depends(get_session)
) -> User:
    uid, iat = claims_from(authorization)
    user = await s.get(User, uid)
    # 账号被合并或注销后旧 token 指向的用户已不存在；编号被新用户复用时，旧 token 签发在新账号创建之前
    if user is None or iat < int(user.created_at.replace(tzinfo=UTC).timestamp()) - 5:
        raise HTTPException(401, "登录已失效")
    return user
