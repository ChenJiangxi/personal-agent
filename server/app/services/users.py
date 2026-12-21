"""账号打通。

小程序登录（code2Session）和服务号用户信息（user/info）都会带 unionid，
前提是两个号绑在同一个开放平台账号下。同一个 unionid 只对应一个 User。
先在一边出现、后来另一边才拿到 unionid 时，把两个 User 合并成一个。
"""

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..timeutil import utcnow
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


async def get_or_create_mp(s: AsyncSession, openid: str, unionid: str | None, privacy_version: str | None = None) -> User:
    user = await _by(s, mp_openid=openid)
    if user:
        if unionid and user.unionid != unionid:
            user = await _attach_unionid(s, user, unionid)
        return user
    if unionid:
        other = await _by(s, unionid=unionid)
        if other:
            other.mp_openid = openid
            if privacy_version and not other.privacy_version:
                other.privacy_version = privacy_version
                other.privacy_accepted_at = utcnow()
            await s.flush()
            return other
    if not privacy_version:
        raise PermissionError('请先阅读并同意使用与隐私说明')
    user = _new_user(
        mp_openid=openid,
        unionid=unionid,
        privacy_version=privacy_version,
        privacy_accepted_at=utcnow(),
    )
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
    await _merge_later_tables(s, primary, secondary)
    # 会员：订单跟着走；两边剩下的会员时间加在一起（买卡只会发生在小程序那一边）
    from ..models import PayOrder

    await s.execute(update(PayOrder).where(PayOrder.user_id == secondary.id).values(user_id=primary.id))
    now = utcnow()
    extra = secondary.member_until - now if secondary.member_until and secondary.member_until > now else None
    if extra:
        base = primary.member_until if primary.member_until and primary.member_until > now else now
        primary.member_until = base + extra
    if secondary.member_expiry_reminded_until and (
        primary.member_expiry_reminded_until is None
        or secondary.member_expiry_reminded_until > primary.member_expiry_reminded_until
    ):
        primary.member_expiry_reminded_until = secondary.member_expiry_reminded_until

    fields = {
        "unionid": secondary.unionid,
        "mp_openid": secondary.mp_openid,
        "oa_openid": secondary.oa_openid,
        "ref_code": secondary.ref_code,
    }
    window = (secondary.oa_window_opened_at, secondary.oa_window_sent, secondary.oa_subscribed)
    sec_referral = (secondary.referred_by, secondary.referral_rewarded, secondary.referral_count or 0)
    if primary.referred_by == secondary.id:
        primary.referred_by = None
    profile_carry = {
        "onboarded": secondary.onboarded,
        "privacy_version": secondary.privacy_version,
        "privacy_accepted_at": secondary.privacy_accepted_at,
        "oa_tutorial": secondary.oa_tutorial,
        "agent_name": secondary.agent_name,
        "user_title": secondary.user_title,
        "agent_style": secondary.agent_style,
        "city": secondary.city,
        "lat": secondary.lat,
        "lon": secondary.lon,
        "timezone": secondary.timezone,
        "nag_interval_min": secondary.nag_interval_min,
        "nag_max": secondary.nag_max,
        "weekly_preview": secondary.weekly_preview,
        "quiet_start": secondary.quiet_start,
        "quiet_end": secondary.quiet_end,
        "briefing_time": secondary.briefing_time,
        "reflection_enabled": secondary.reflection_enabled,
        "reflection_time": secondary.reflection_time,
        "step_goal": secondary.step_goal,
        "werun": secondary.werun,
    }
    # 先清掉 secondary 的唯一字段并删除，再写到 primary，避免唯一约束冲突
    secondary.unionid = secondary.mp_openid = secondary.oa_openid = secondary.ref_code = None
    await s.flush()
    await s.delete(secondary)
    await s.flush()
    for k, v in fields.items():
        if v and not getattr(primary, k):
            setattr(primary, k, v)
    sec_referred_by, sec_rewarded, sec_ref_count = sec_referral
    primary.referral_count = (primary.referral_count or 0) + sec_ref_count
    if not primary.referred_by and sec_referred_by and sec_referred_by != primary.id:
        primary.referred_by = sec_referred_by
        if sec_rewarded:
            primary.referral_rewarded = True
    elif sec_rewarded and not primary.referral_rewarded:
        primary.referral_rewarded = True
    if fields["oa_openid"] and primary.oa_openid == fields["oa_openid"]:
        primary.oa_window_opened_at, primary.oa_window_sent, primary.oa_subscribed = window
    if profile_carry["onboarded"] and not primary.onboarded:
        primary.onboarded = True
    if profile_carry["privacy_version"] and not primary.privacy_version:
        primary.privacy_version = profile_carry["privacy_version"]
        primary.privacy_accepted_at = profile_carry["privacy_accepted_at"]
    if (profile_carry["oa_tutorial"] or 0) > (primary.oa_tutorial or 0):
        primary.oa_tutorial = profile_carry["oa_tutorial"]
    if profile_carry["agent_name"] and not primary.agent_name:
        primary.agent_name = profile_carry["agent_name"]
    if profile_carry["user_title"] and not primary.user_title:
        primary.user_title = profile_carry["user_title"]
    if profile_carry["agent_style"] and profile_carry["agent_style"] != "gentle" and primary.agent_style == "gentle":
        primary.agent_style = profile_carry["agent_style"]
    if profile_carry["city"] and not primary.city:
        primary.city, primary.lat, primary.lon = profile_carry["city"], profile_carry["lat"], profile_carry["lon"]
    if profile_carry["timezone"] and profile_carry["timezone"] != "Asia/Shanghai" and primary.timezone == "Asia/Shanghai":
        primary.timezone = profile_carry["timezone"]
    if profile_carry["nag_interval_min"] and profile_carry["nag_interval_min"] != 20 and primary.nag_interval_min == 20:
        primary.nag_interval_min = profile_carry["nag_interval_min"]
    if profile_carry["nag_max"] is not None and profile_carry["nag_max"] != 1 and primary.nag_max == 1:
        primary.nag_max = profile_carry["nag_max"]
    if profile_carry["weekly_preview"] and not primary.weekly_preview:
        primary.weekly_preview = True
    if profile_carry["quiet_start"] and profile_carry["quiet_start"] != "23:00" and primary.quiet_start == "23:00":
        primary.quiet_start = profile_carry["quiet_start"]
    if profile_carry["quiet_end"] and profile_carry["quiet_end"] != "08:00" and primary.quiet_end == "08:00":
        primary.quiet_end = profile_carry["quiet_end"]
    if profile_carry["briefing_time"] and profile_carry["briefing_time"] != "07:30" and primary.briefing_time == "07:30":
        primary.briefing_time = profile_carry["briefing_time"]
    if profile_carry["reflection_enabled"] and not primary.reflection_enabled:
        primary.reflection_enabled = True
    if profile_carry["reflection_time"] and profile_carry["reflection_time"] != "21:30" and primary.reflection_time == "21:30":
        primary.reflection_time = profile_carry["reflection_time"]
    if profile_carry["step_goal"] and not primary.step_goal:
        primary.step_goal = profile_carry["step_goal"]
    if profile_carry["werun"] and not primary.werun:
        primary.werun = True
    await s.flush()
    return primary


async def _merge_later_tables(s: AsyncSession, primary: User, secondary: User) -> None:
    """后面几批加的表：目标、文档、收藏、身边的人、专属页面、固定支出、预算、邮箱、家庭、订阅日历。"""
    from ..models import (
        Bill, Budget, Document, Family, FamilyMember, Goal, GoalStep, MailAccount, Person, SavedItem, SharedList, Space,
    )

    from ..models import (
        Automation, AutomationRun, Briefing, ChatRequest, FocusSession, HealthMetric, Idea, JournalEntry, LabReport,
        LoginEvent, Meal, Medication, ProductEvent, Recording, StepDay, ToolCall, Topic, Trace, UsageDaily,
    )

    for model in (Goal, GoalStep, Document, SavedItem, Person, Space, Bill, Idea, Automation, AutomationRun, ToolCall,
                  Topic, Trace, HealthMetric, LabReport, Meal, Medication, Recording, FocusSession):
        await s.execute(update(model).where(model.user_id == secondary.id).values(user_id=primary.id))
    # 每日用量按天合并（同一天把两边条数相加），避免合并后重复计数或丢失限额
    sec_usage = (await s.execute(select(UsageDaily).where(UsageDaily.user_id == secondary.id))).scalars().all()
    if sec_usage:
        pri_usage = {
            u.day: u
            for u in (await s.execute(select(UsageDaily).where(UsageDaily.user_id == primary.id))).scalars().all()
        }
        for u in sec_usage:
            if u.day in pri_usage:
                p_u = pri_usage[u.day]
                p_u.calls = (p_u.calls or 0) + (u.calls or 0)
                p_u.prompt_tokens = (p_u.prompt_tokens or 0) + (u.prompt_tokens or 0)
                p_u.completion_tokens = (p_u.completion_tokens or 0) + (u.completion_tokens or 0)
                p_u.messages = (p_u.messages or 0) + (u.messages or 0)
                await s.delete(u)
            else:
                u.user_id = primary.id
    await s.execute(update(ProductEvent).where(ProductEvent.user_id == secondary.id).values(user_id=primary.id))
    await s.execute(update(LoginEvent).where(LoginEvent.user_id == secondary.id).values(user_id=primary.id))
    await s.execute(
        update(User).where(User.referred_by == secondary.id, User.id != primary.id).values(referred_by=primary.id)
    )
    # 聊天去重编号也随账号走；两边碰巧同号时保留主账号记录，避免重试再次执行。
    request_ids = set((await s.execute(select(ChatRequest.client_request_id).where(
        ChatRequest.user_id == primary.id))).scalars())
    if request_ids:
        await s.execute(delete(ChatRequest).where(
            ChatRequest.user_id == secondary.id, ChatRequest.client_request_id.in_(request_ids)))
    await s.execute(update(ChatRequest).where(ChatRequest.user_id == secondary.id).values(user_id=primary.id))
    # 步数、日记每人每天一条：主账号那天已有的，丢掉次账号的
    for model in (StepDay, JournalEntry):
        have_days = set((await s.execute(select(model.day).where(model.user_id == primary.id))).scalars())
        if have_days:
            await s.execute(delete(model).where(model.user_id == secondary.id, model.day.in_(have_days)))
        await s.execute(update(model).where(model.user_id == secondary.id).values(user_id=primary.id))
    # 早报每人每天一份，次账号的直接丢掉（第二天会重新生成）
    await s.execute(delete(Briefing).where(Briefing.user_id == secondary.id))
    # 预算按分类每人一行：主账号已有的分类丢掉次账号的
    have = set((await s.execute(select(Budget.category).where(Budget.user_id == primary.id))).scalars())
    await s.execute(delete(Budget).where(Budget.user_id == secondary.id, Budget.category.in_(have)))
    await s.execute(update(Budget).where(Budget.user_id == secondary.id).values(user_id=primary.id))
    # 邮箱每人一个
    if (await s.execute(select(MailAccount.id).where(MailAccount.user_id == primary.id))).first():
        await s.execute(delete(MailAccount).where(MailAccount.user_id == secondary.id))
    else:
        await s.execute(update(MailAccount).where(MailAccount.user_id == secondary.id).values(user_id=primary.id))
    # 家庭：主账号没有家庭就接过次账号的成员身份；都有的话，次账号建的家庭交给里面最早加入的人，没人就解散
    await s.execute(update(SharedList).where(SharedList.created_by == secondary.id).values(created_by=primary.id))
    p_member = (await s.execute(select(FamilyMember).where(FamilyMember.user_id == primary.id))).scalar_one_or_none()
    s_member = (await s.execute(select(FamilyMember).where(FamilyMember.user_id == secondary.id))).scalar_one_or_none()
    if s_member is not None:
        if p_member is None:
            s_member.user_id = primary.id
            await s.execute(update(Family).where(Family.owner_id == secondary.id).values(owner_id=primary.id))
        else:
            fam = await s.get(Family, s_member.family_id)
            await s.delete(s_member)
            await s.flush()
            if fam is not None and fam.owner_id == secondary.id:
                heir = (await s.execute(select(FamilyMember).where(FamilyMember.family_id == fam.id)
                                        .order_by(FamilyMember.id))).scalars().first()
                if heir is not None:
                    fam.owner_id = heir.user_id
                else:
                    from ..models import ListItem

                    lists = [sl.id for sl in (await s.execute(select(SharedList).where(SharedList.family_id == fam.id))).scalars()]
                    if lists:
                        await s.execute(update(ListItem).where(ListItem.shared_list_id.in_(lists)).values(shared_list_id=None))
                    await s.delete(fam)
    # 订阅日历链接：主账号没开过就沿用次账号的，已订阅的日历不用重新加
    if secondary.calendar_token and not primary.calendar_token:
        token = secondary.calendar_token
        secondary.calendar_token = None
        await s.flush()
        primary.calendar_token = token
    await s.flush()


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
