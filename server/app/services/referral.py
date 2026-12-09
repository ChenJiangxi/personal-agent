"""邀请朋友：朋友填了你的邀请码（或从你分享的卡片进来）、并完成首次设置，你们俩各加几天会员。

防刷：
- 只有新账号能被邀请：注册 7 天以内、之前没被邀请过、不是自己；
- 奖励在被邀请的人完成首次设置时才发，每个被邀请的人只发一次；
- 一个人最多因为邀请拿 referral_max_per_user 次奖励，超过以后朋友照样拿，邀请人不再加。
referral_days=0 时整个功能关掉。界面文案不写「分享得奖励」，避开小程序「诱导分享」的条款。
"""

import logging
import secrets
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import User
from ..timeutil import utcnow
from . import membership

log = logging.getLogger(__name__)

_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 去掉 0/O、1/I，口头念、手抄都不容易错
NEW_ACCOUNT_DAYS = 7


def enabled() -> bool:
    return get_settings().referral_days > 0


async def code_of(s: AsyncSession, user: User) -> str:
    if not user.ref_code:
        for _ in range(8):
            code = "".join(secrets.choice(_ALPHABET) for _ in range(6))
            taken = (await s.execute(select(User.id).where(User.ref_code == code))).first()
            if not taken:
                user.ref_code = code
                await s.flush()
                break
    return user.ref_code or ""


def can_be_invited(user: User) -> bool:
    return (enabled() and not user.referred_by and not user.referral_rewarded
            and user.created_at is not None and utcnow() - user.created_at <= timedelta(days=NEW_ACCOUNT_DAYS))


async def attach(s: AsyncSession, user: User, code: str) -> str:
    """记下是谁邀请的。返回空字符串表示成功，否则是给用户看的原因。"""
    if not enabled():
        return "邀请活动没开"
    code = (code or "").strip().upper()
    if not code:
        return "邀请码是空的"
    if not can_be_invited(user):
        return "只有新注册 7 天内、还没填过邀请码的账号能填"
    inviter = (await s.execute(select(User).where(User.ref_code == code))).scalar_one_or_none()
    if inviter is None:
        return "没找到这个邀请码"
    if inviter.id == user.id:
        return "不能填自己的邀请码"
    user.referred_by = inviter.id
    await s.flush()
    if user.onboarded:
        await maybe_reward(s, user)
    return ""


async def maybe_reward(s: AsyncSession, user: User) -> int:
    """被邀请的人完成首次设置时调用：两边各加天数，只发一次。返回给被邀请人加的天数。"""
    st = get_settings()
    if not (enabled() and user.referred_by and not user.referral_rewarded and user.onboarded):
        return 0
    days = st.referral_days
    user.referral_rewarded = True
    membership.add_days(user, days)
    inviter = await s.get(User, user.referred_by)
    if inviter is not None:
        got = (await s.execute(select(func.count()).select_from(User).where(
            User.referred_by == inviter.id, User.referral_rewarded.is_(True), User.id != user.id))).scalar_one()
        if got < st.referral_max_per_user:
            membership.add_days(inviter, days)
    await s.flush()
    log.info("邀请奖励 user=%s inviter=%s +%s 天", user.id, user.referred_by, days)
    return days


async def status(s: AsyncSession, user: User) -> dict:
    st = get_settings()
    if not enabled():
        return {"enabled": False}
    rewarded = (await s.execute(select(func.count()).select_from(User).where(
        User.referred_by == user.id, User.referral_rewarded.is_(True)))).scalar_one()
    joined = (await s.execute(select(func.count()).select_from(User).where(User.referred_by == user.id))).scalar_one()
    return {
        "enabled": True,
        "code": await code_of(s, user),
        "days": st.referral_days,
        "joined": joined,  # 填了你的码的人
        "rewarded": rewarded,  # 其中完成了首次设置的人
        "earned_days": min(rewarded, st.referral_max_per_user) * st.referral_days,
        "max_times": st.referral_max_per_user,
        "can_enter_code": can_be_invited(user),
    }
