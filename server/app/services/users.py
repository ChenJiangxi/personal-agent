"""账号打通。

小程序登录（code2Session）和服务号用户信息（user/info）都会带 unionid，
前提是两个号绑在同一个开放平台账号下。同一个 unionid 只对应一个 User。
先在一边出现、后来另一边才拿到 unionid 时，把两个 User 合并成一个。
"""

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import (
    Activity, Attachment, ConversationSummary, Expense, Habit, HabitCheckin, InboxItem, Invite, ListItem, Memory,
    Message, Occurrence, ProfileVersion, Proposal, Reminder, StandingIntent, SubscriptionCredit, Task, User,
    UserProfile, UserSkill,
)
from ..wechat import oa

log = logging.getLogger(__name__)


async def _by(s: AsyncSession, **kw) -> User | None:
    (col, val), = kw.items()
    if not val:
        return None
    return (await s.execute(select(User).where(getattr(User, col) == val))).scalar_one_or_none()


def _new_user(**kw) -> User:
    st = get_settings()
    return User(timezone=st.default_timezone, **kw)


async def get_or_create_mp(s: AsyncSession, openid: str, unionid: str | None) -> User:
    user = await _by(s, mp_openid=openid)
    if user:
        if unionid and user.unionid != unionid:
            user = await _attach_unionid(s, user, unionid)
        return user
    if unionid:
        other = await _by(s, unionid=unionid)
        if other:
            other.mp_openid = openid
            await s.flush()
            return other
    user = _new_user(mp_openid=openid, unionid=unionid)
    s.add(user)
    await s.flush()
    return user


async def get_or_create_oa(s: AsyncSession, openid: str) -> User:
    user = await _by(s, oa_openid=openid)
    if user and user.unionid:
        return user
    unionid = None
    try:
        info = await oa.user_info(openid)
        unionid = info.get("unionid")
    except Exception as e:  # noqa: BLE001
        log.warning("取服务号用户 unionid 失败 %s：%s", openid, e)
    if user:
        if unionid:
            user = await _attach_unionid(s, user, unionid)
        return user
    if unionid:
        other = await _by(s, unionid=unionid)
        if other:
            other.oa_openid = openid
            await s.flush()
            return other
    user = _new_user(oa_openid=openid, unionid=unionid)
    s.add(user)
    await s.flush()
    return user


async def _attach_unionid(s: AsyncSession, user: User, unionid: str) -> User:
    other = await _by(s, unionid=unionid)
    if other is None or other.id == user.id:
        user.unionid = unionid
        await s.flush()
        return user
    primary, secondary = (other, user) if other.id < user.id else (user, other)
    return await merge(s, primary, secondary)


async def merge(s: AsyncSession, primary: User, secondary: User) -> User:
    """把 secondary 的数据挪到 primary，然后删掉 secondary。"""
    log.info("合并用户 %s ← %s", primary.id, secondary.id)
    for model in (Message, Memory, Reminder, Occurrence, Attachment, ListItem, Expense, Habit, HabitCheckin, Proposal,
                  Activity, StandingIntent, Task, InboxItem, ProfileVersion):
        await s.execute(update(model).where(model.user_id == secondary.id).values(user_id=primary.id))
    # 画像和摘要每人一行：主账号没有才挪过来，否则丢弃次账号的；技能按名字去重
    for model in (UserProfile, ConversationSummary):
        if await s.get(model, primary.id) is None:
            await s.execute(update(model).where(model.user_id == secondary.id).values(user_id=primary.id))
        else:
            await s.execute(delete(model).where(model.user_id == secondary.id))
    primary_skills = set((await s.execute(select(UserSkill.name).where(UserSkill.user_id == primary.id))).scalars())
    await s.execute(delete(UserSkill).where(UserSkill.user_id == secondary.id, UserSkill.name.in_(primary_skills)))
    await s.execute(update(UserSkill).where(UserSkill.user_id == secondary.id).values(user_id=primary.id))
    await s.execute(update(Reminder).where(Reminder.watcher_user_id == secondary.id).values(watcher_user_id=primary.id))
    await s.execute(update(Invite).where(Invite.from_user_id == secondary.id).values(from_user_id=primary.id))
    await s.execute(update(Invite).where(Invite.accepted_user_id == secondary.id).values(accepted_user_id=primary.id))

    sec_credits = (
        await s.execute(select(SubscriptionCredit).where(SubscriptionCredit.user_id == secondary.id))
    ).scalars().all()
    for c in sec_credits:
        row = await credit_row(s, primary.id, c.template_id)
        row.credits += c.credits
    await s.execute(delete(SubscriptionCredit).where(SubscriptionCredit.user_id == secondary.id))

    fields = {
        "unionid": secondary.unionid,
        "mp_openid": secondary.mp_openid,
        "oa_openid": secondary.oa_openid,
    }
    window = (secondary.oa_window_opened_at, secondary.oa_window_sent, secondary.oa_subscribed)
    # 先清掉 secondary 的唯一字段并删除，再写到 primary，避免唯一约束冲突
    secondary.unionid = secondary.mp_openid = secondary.oa_openid = None
    await s.flush()
    await s.delete(secondary)
    await s.flush()
    for k, v in fields.items():
        if v and not getattr(primary, k):
            setattr(primary, k, v)
    if fields["oa_openid"] and primary.oa_openid == fields["oa_openid"]:
        primary.oa_window_opened_at, primary.oa_window_sent, primary.oa_subscribed = window
    await s.flush()
    return primary


async def credit_row(s: AsyncSession, user_id: int, template_id: str) -> SubscriptionCredit:
    row = (
        await s.execute(
            select(SubscriptionCredit).where(
                SubscriptionCredit.user_id == user_id, SubscriptionCredit.template_id == template_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = SubscriptionCredit(user_id=user_id, template_id=template_id, credits=0)
        s.add(row)
        await s.flush()
    return row


async def credits(s: AsyncSession, user_id: int) -> int:
    """只读查询，不建行。"""
    tid = get_settings().mp_reminder_template_id
    if not tid:
        return 0
    n = (
        await s.execute(
            select(SubscriptionCredit.credits).where(
                SubscriptionCredit.user_id == user_id, SubscriptionCredit.template_id == tid
            )
        )
    ).scalar_one_or_none()
    return n or 0
