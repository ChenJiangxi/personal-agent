from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base
from .timeutil import utcnow


class User(Base):
    """一个人。小程序和服务号的 openid 靠 UnionID 对到同一行。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    unionid: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    mp_openid: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    oa_openid: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    oa_subscribed: Mapped[bool] = mapped_column(Boolean, default=False)

    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    nag_interval_min: Mapped[int] = mapped_column(Integer, default=10)
    nag_max: Mapped[int] = mapped_column(Integer, default=2)
    city: Mapped[str | None] = mapped_column(String(64))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    followups_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weekly_preview: Mapped[bool] = mapped_column(Boolean, default=False)
    # 用户给助理起的名字、性格、头像；onboarded=False 时小程序先走首次设置
    agent_name: Mapped[str | None] = mapped_column(String(16))
    agent_style: Mapped[str] = mapped_column(String(16), default="gentle")  # gentle | crisp | witty
    avatar: Mapped[str] = mapped_column(String(16), default="persimmon")
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)

    # 服务号客服消息窗口：用户发消息后 48 小时内最多下发 5 条
    oa_window_opened_at: Mapped[datetime | None] = mapped_column(DateTime)
    oa_window_sent: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SubscriptionCredit(Base):
    """小程序一次性订阅消息的剩余额度：用户同意一次 +1，发一条 -1。"""

    __tablename__ = "subscription_credits"
    __table_args__ = (UniqueConstraint("user_id", "template_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    template_id: Mapped[str] = mapped_column(String(128))
    credits: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Message(Base):
    """聊天记录。小程序、服务号和主动推送共用一份，模型看到的是同一段上下文。"""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    text: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(8))  # mp | oa | push
    # 主动推送的提醒对应哪一次到点；小程序据此把这条消息显示成可操作的提醒卡片
    occurrence_id: Mapped[int | None] = mapped_column(ForeignKey("occurrences.id", ondelete="SET NULL"))
    attachment_ids: Mapped[list | None] = mapped_column(JSON)
    actions: Mapped[list | None] = mapped_column(JSON)  # 这条回复里执行过的工具结果，重新加载聊天时还原小条和卡片
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Reminder(Base):
    """提醒规则。一次性提醒用 at；重复提醒用 repeat。"""

    __tablename__ = "reminders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    note: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="notify")  # notify | agent | followup | habit
    prompt: Mapped[str] = mapped_column(Text, default="")  # kind=agent：到点让模型做什么
    at: Mapped[datetime | None] = mapped_column(DateTime)  # UTC
    repeat: Mapped[dict | None] = mapped_column(JSON)  # {freq, time, weekdays, day}
    timezone: Mapped[str] = mapped_column(String(64))
    next_fire_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # UTC
    require_confirm: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | finished | cancelled
    system_key: Mapped[str | None] = mapped_column(String(32))  # 系统建的提醒，如 weekly_preview
    habit_id: Mapped[int | None] = mapped_column(ForeignKey("habits.id", ondelete="CASCADE"))
    # 别人帮你设的：谁在关心（确认或错过时通知 TA）、TA 怎么自称
    watcher_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    from_label: Mapped[str | None] = mapped_column(String(32))
    watcher_label: Mapped[str | None] = mapped_column(String(32))  # 关心的人怎么称呼提醒的主人，如「妈妈」
    # kind=watch：盯什么（prompt 里）、上次查到的情况、查到变化后是否停、盯到哪天
    watch_state: Mapped[str] = mapped_column(Text, default="")
    watch_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    stop_after_notify: Mapped[bool] = mapped_column(Boolean, default=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Occurrence(Base):
    """提醒的某一次到点。

    pending 待发 → sent 已发待确认 → confirmed / missed
    pending → done（无需确认）/ undelivered（没有能用的通道）
    """

    __tablename__ = "occurrences"

    id: Mapped[int] = mapped_column(primary_key=True)
    reminder_id: Mapped[int] = mapped_column(ForeignKey("reminders.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # UTC
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    content: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime)
    nag_count: Mapped[int] = mapped_column(Integer, default=0)
    next_nag_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    last_channel: Mapped[str | None] = mapped_column(String(8))  # oa | mp
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Attachment(Base):
    """用户发来的图片或文件。原文件过了保留期会删掉，提取出的文字留着。"""

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # image | file | voice
    name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str | None] = mapped_column(String(500))  # 删掉原文件后为 None
    text: Mapped[str] = mapped_column(Text, default="")  # 提取出的文字或图片描述
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ListItem(Base):
    __tablename__ = "list_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    list_name: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(String(200))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    done_at: Mapped[datetime | None] = mapped_column(DateTime)


class Expense(Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)  # 用分存，避免小数误差
    category: Mapped[str] = mapped_column(String(16), default="其他")
    note: Mapped[str] = mapped_column(String(200), default="")
    spent_at: Mapped[datetime] = mapped_column(DateTime, index=True)  # UTC
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Habit(Base):
    __tablename__ = "habits"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    remind_time: Mapped[str | None] = mapped_column(String(5))  # HH:MM，没有每日提醒为 None
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class HabitCheckin(Base):
    __tablename__ = "habit_checkins"
    __table_args__ = (UniqueConstraint("habit_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    habit_id: Mapped[int] = mapped_column(ForeignKey("habits.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Invite(Base):
    """帮家人设的提醒：先存成邀请，对方点开分享卡片接受后，在对方名下建提醒。"""

    __tablename__ = "invites"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    from_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    for_label: Mapped[str] = mapped_column(String(32))
    from_label: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON)  # {title, note, at（发起人时区的本地时间）, repeat, tz}
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | accepted | expired
    accepted_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reminder_id: Mapped[int | None] = mapped_column(ForeignKey("reminders.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Proposal(Base):
    """先问再做：模型想办的几件事，等用户点头后逐项执行。"""

    __tablename__ = "proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    summary: Mapped[str] = mapped_column(Text)
    items: Mapped[list] = mapped_column(JSON)  # [{tool, args, label}]
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected | expired
    results: Mapped[list | None] = mapped_column(JSON)  # [{index, ok, label}]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)


class Activity(Base):
    """小盯做过的事，给用户看、能撤销。ref 记撤销要用的东西。"""

    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(300))
    ref: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime)
