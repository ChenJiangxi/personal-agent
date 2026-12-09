"""邀请朋友：朋友填了你的邀请码（或从你分享的卡片进来）、并完成首次设置，你们俩各加几天会员。

防刷：
- 只有新账号能被邀请：注册 7 天以内、之前没被邀请过、不是自己；
- 奖励在被邀请的人完成首次设置时才发，每个被邀请的人只发一次；
- 一个人最多因为邀请拿 referral_max_per_user 次奖励，超过以后朋友照样拿，邀请人不再加。
referral_days=0 时整个功能关掉。界面文案不写「分享得奖励」，避开小程序「诱导分享」的条款。
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import ReferralClaim, User
from ..timeutil import utcnow
from . import membership

log = logging.getLogger(__name__)

_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 去掉 0/O、1/I，口头念、手抄都不容易错
NEW_ACCOUNT_DAYS = 7


def enabled() -> bool:
    st = get_settings()
    return st.membership_enabled and st.referral_days > 0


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


def _wx_hash(user: User) -> str:
    """微信身份（优先 unionid）的单向哈希，加了服务端密钥，库里看不出是谁。"""
    ident = user.unionid or user.mp_openid or user.oa_openid or f"id:{user.id}"
    return hmac.new(get_settings().jwt_secret.encode(), ident.encode(), hashlib.sha256).hexdigest()


async def _claimed(s: AsyncSession, user: User) -> bool:
    return (await s.execute(select(ReferralClaim.id).where(ReferralClaim.wx_hash == _wx_hash(user)))).first() is not None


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
    if await _claimed(s, user):
        return "这个微信号已经领过邀请奖励"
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
    if await _claimed(s, user):
        await s.flush()  # 这个微信号注销重来过：不再给任何一方加天数
        log.info("邀请奖励跳过（同一微信号领过）user=%s", user.id)
        return 0
    s.add(ReferralClaim(wx_hash=_wx_hash(user)))
    membership.add_days(user, days)
    # 邀请人的次数原子加一，到上限就不加（被邀请人注销也不回退，绕不过上限）
    res = await s.execute(
        update(User).where(User.id == user.referred_by, User.referral_count < st.referral_max_per_user)
        .values(referral_count=User.referral_count + 1)
    )
    if res.rowcount:
        inviter = await s.get(User, user.referred_by)
        if inviter is not None:
            await s.refresh(inviter, ["member_until", "referral_count"])
            membership.add_days(inviter, days)
    await s.flush()
    log.info("邀请奖励 user=%s inviter=%s +%s 天", user.id, user.referred_by, days)
    return days


async def status(s: AsyncSession, user: User) -> dict:
    st = get_settings()
    if not enabled():
        return {"enabled": False}
    rewarded = (await s.execute(select(func.count()).select_from(User).where(
        User.referred_by == user.id, User.referral_rewarded.is_(True)))).scalar_one()  # 现在还在的人
    joined = (await s.execute(select(func.count()).select_from(User).where(User.referred_by == user.id))).scalar_one()
    return {
        "enabled": True,
        "code": await code_of(s, user),
        "days": st.referral_days,
        "joined": joined,  # 填了你的码的人
        "rewarded": rewarded,  # 其中完成了首次设置的人
        "earned_days": (user.referral_count or 0) * st.referral_days,
        "max_times": st.referral_max_per_user,
        "can_enter_code": can_be_invited(user),
    }
