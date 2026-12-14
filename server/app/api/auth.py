from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Reminder, User
from ..reminders.schedule import next_fire
from ..schemas import config_out, user_out
from ..services import safety, settings, users
from ..timeutil import utcnow
from ..wechat import mp
from ..wechat.client import WeChatAPIError
from .deps import current_user, get_session, issue_token

router = APIRouter()


class LoginIn(BaseModel):
    code: str
    privacy_version: str | None = Field(default=None, max_length=32)
    ref: str | None = Field(default=None, max_length=12)  # 从别人分享的卡片进来时带的邀请码


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, s: AsyncSession = Depends(get_session)):
    try:
        info = await mp.code2session(body.code)
    except WeChatAPIError as e:
        raise HTTPException(400, f"微信登录失败：{e.errmsg}") from None
    t0 = utcnow()
    try:
        user = await users.get_or_create_mp(s, info["openid"], info.get("unionid"), body.privacy_version)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None
    from ..models import LoginEvent

    # 注册和登录记录（网络安全法：网络日志留存不少于六个月）。只记时间、方式、IP、设备，夜里删 190 天以前的
    s.add(LoginEvent(user_id=user.id, kind="register" if user.created_at and user.created_at >= t0 else "login",
                     channel="mp", ip=_client_ip(request), user_agent=(request.headers.get("user-agent") or "")[:300]))
    if body.ref:
        from ..services import referral

        if referral.can_be_invited(user):
            await referral.attach(s, user, body.ref)  # 码不对就算了，不影响登录
    await s.commit()
    return {
        "token": issue_token(user.id),
        "user": user_out(user, await users.credits(s, user.id)),
        "config": config_out(),
    }


def _client_ip(request: Request) -> str:
    """nginx 转过来的真实 IP（deploy/nginx.conf 设了 X-Real-IP）；只有请求来自本机的 nginx 时才信这个头。"""
    peer = request.client.host if request.client else ""
    if peer in ("127.0.0.1", "::1"):
        return (request.headers.get("x-real-ip") or peer)[:64]
    return peer[:64]


@router.get("/me")
async def me(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"user": user_out(user, await users.credits(s, user.id)), "config": config_out()}


class MePatch(BaseModel):
    timezone: str | None = None
    nag_interval_min: int | None = Field(default=None, ge=1, le=240)
    nag_max: int | None = Field(default=None, ge=0, le=5)
    city: str | None = Field(default=None, max_length=32)
    followups: bool | None = None
    weekly_preview: bool | None = None
    agent_name: str | None = Field(default=None, min_length=1, max_length=12)
    agent_style: Literal["gentle", "crisp", "witty"] | None = None
    user_title: str | None = Field(default=None, max_length=8)  # 空字符串 = 不加称呼
    avatar: str | None = Field(default=None, max_length=16)  # 只有记事柴一种；旧版小程序还会传柿子等，照收
    onboarded: bool | None = None
    privacy_version: str | None = Field(default=None, min_length=1, max_length=32)
    proactive: bool | None = None
    quiet_start: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quiet_end: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    briefing: bool | None = None
    briefing_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    werun: bool | None = None  # 只能关；打开要走 POST /api/werun（带上微信给的加密数据）
    step_goal: int | None = Field(default=None, ge=0, le=50000)
    reflection: bool | None = None
    reflection_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


@router.patch("/me")
async def update_me(body: MePatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.agent_name, body.user_title, body.city, scene=1)
    if body.timezone and body.timezone != user.timezone:
        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(400, "时区不存在") from None
        user.timezone = body.timezone
        # 重复提醒按新时区的同一钟点重新排；一次性提醒保持原来的绝对时间
        active = (
            await s.execute(select(Reminder).where(Reminder.user_id == user.id, Reminder.status == "active"))
        ).scalars().all()
        for r in active:
            r.timezone = body.timezone
            if r.repeat:
                r.next_fire_at = next_fire(r.repeat, r.timezone, utcnow())
    if body.nag_interval_min is not None:
        user.nag_interval_min = body.nag_interval_min
    if body.nag_max is not None:
        user.nag_max = body.nag_max
    if body.city is not None:
        if body.city.strip():
            await settings.set_city(user, body.city)
        else:
            user.city = user.lat = user.lon = None
    if body.followups is not None:
        user.followups_enabled = body.followups
    if body.weekly_preview is not None:
        await settings.set_weekly_preview(s, user, body.weekly_preview)
    if body.agent_name is not None:
        user.agent_name = body.agent_name.strip()
    if body.agent_style is not None:
        user.agent_style = body.agent_style
    if body.user_title is not None:
        user.user_title = body.user_title.strip() or None
    if body.avatar is not None:
        user.avatar = "shiba"
    if body.onboarded is not None:
        user.onboarded = body.onboarded
        if body.onboarded:
            from ..services import referral

            await referral.maybe_reward(s, user)  # 被邀请来的，完成首次设置时双方各加天数
    if body.privacy_version is not None and body.privacy_version != user.privacy_version:
        user.privacy_version = body.privacy_version
        user.privacy_accepted_at = utcnow()
    if body.proactive is not None:
        user.proactive_enabled = body.proactive
    if body.quiet_start:
        user.quiet_start = body.quiet_start
    if body.quiet_end:
        user.quiet_end = body.quiet_end
    if body.briefing is not None:
        user.briefing_enabled = body.briefing
    if body.briefing_time:
        user.briefing_time = body.briefing_time
    if body.werun is False:
        user.werun = False
    if body.step_goal is not None:
        user.step_goal = body.step_goal
    if body.reflection is not None:
        user.reflection_enabled = body.reflection
    if body.reflection_time:
        user.reflection_time = body.reflection_time
    await s.commit()
    return {"user": user_out(user, await users.credits(s, user.id)), "config": config_out()}
