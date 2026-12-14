"""数据库对象 → 接口 JSON。字段含义见 docs/api.md。"""

from .config import effective_oa_username, get_settings
from .models import Attachment, Memory, Message, Occurrence, Reminder, User
from .reminders.schedule import repeat_text
from .timeutil import iso_local


def user_out(u: User, credits: int) -> dict:
    return {
        "id": u.id,
        "has_oa": bool(u.oa_openid and u.oa_subscribed),
        "timezone": u.timezone,
        "nag_interval_min": u.nag_interval_min,
        "nag_max": u.nag_max,
        "credits": credits,
        "city": u.city or "",
        "followups": u.followups_enabled,
        "weekly_preview": u.weekly_preview,
        "agent_name": agent_name_of(u),
        "agent_style": u.agent_style or "gentle",
        "user_title": u.user_title or "",
        "avatar": "shiba",  # 只有记事柴一种样子；旧数据里的柿子等也按它返回
        "onboarded": bool(u.onboarded),
        "privacy_version": u.privacy_version or "",
        "proactive": bool(u.proactive_enabled),
        "quiet_start": u.quiet_start or "23:00",
        "quiet_end": u.quiet_end or "08:00",
        "briefing": bool(u.briefing_enabled),
        "briefing_time": u.briefing_time or "07:30",
        "werun": bool(u.werun),
        "step_goal": u.step_goal or 0,
        "reflection": bool(u.reflection_enabled),
        "reflection_time": u.reflection_time or "21:30",
        "is_member": _is_member(u),
        "member_until": iso_local(u.member_until, u.timezone) if u.member_until else None,
        "member_expiring": _member_expiring(u),
    }


def _is_member(u: User) -> bool:
    from .services import membership

    return membership.is_member(u)


def _member_expiring(u: User) -> bool:
    from .services import membership

    return membership.expiring_soon(u)


def agent_name_of(u: User) -> str:
    return u.agent_name or get_settings().agent_name


def config_out() -> dict:
    s = get_settings()
    return {
        "agent_name": s.agent_name,
        "oa_name": s.oa_name,
        "oa_username": effective_oa_username(),
        "reminder_template_id": s.mp_reminder_template_id,
        "membership": s.membership_enabled,
        "referral_days": s.referral_days if s.membership_enabled else 0,  # 0 = 不开邀请
        "ai_notice": s.ai_model_notice,  # 所用模型和备案编号，「我的 → 关于」公示
    }


def reminder_out(r: Reminder) -> dict:
    tz = r.timezone
    return {
        "id": r.id,
        "title": r.title,
        "note": r.note or "",
        "kind": r.kind,
        "at": iso_local(r.at, tz) if not r.repeat else None,
        "repeat": r.repeat,
        "repeat_text": repeat_text(r.repeat),
        "next_fire_at": iso_local(r.next_fire_at, tz) if r.status == "active" else None,
        "require_confirm": r.require_confirm,
        "status": r.status,
        "from_label": r.from_label,
        "lead_min": r.lead_min or 0,
        "watch": {
            "check": r.prompt,
            "last_status": r.watch_state or None,
            "checked_at": iso_local(r.watch_checked_at, tz),
            "stop_after_notify": r.stop_after_notify,
            "ends_at": iso_local(r.ends_at, tz),
        } if r.kind == "watch" else None,
    }


def occurrence_out(o: Occurrence, r: Reminder, tz: str) -> dict:
    return {
        "id": o.id,
        "reminder_id": o.reminder_id,
        "title": r.title,
        "note": r.note or "",
        "content": o.content or "",
        "scheduled_at": iso_local(o.scheduled_at, tz),
        "status": o.status,
        "nag_count": o.nag_count,
        "confirmed_at": iso_local(o.confirmed_at, tz),
    }


def attachment_out(a: Attachment) -> dict:
    from .media import signed_url

    return {"id": a.id, "kind": a.kind, "name": a.name, "size": a.size, "url": signed_url(a)}


def message_out(m: Message, tz: str, occurrence: dict | None = None, attachments: list[dict] | None = None) -> dict:
    return {
        "id": m.id,
        "role": m.role,
        "text": m.text,
        "channel": m.channel,
        "created_at": iso_local(m.created_at, tz),
        "occurrence": occurrence,
        "attachments": attachments or [],
        "actions": m.actions or [],
    }


def memory_out(m: Memory, tz: str) -> dict:
    return {"id": m.id, "content": m.content, "created_at": iso_local(m.created_at, tz)}
