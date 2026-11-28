from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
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
    kind: Mapped[str] = mapped_column(String(16), default="notify")  # notify | agent
    prompt: Mapped[str] = mapped_column(Text, default="")  # kind=agent：到点让模型做什么
    at: Mapped[datetime | None] = mapped_column(DateTime)  # UTC
    repeat: Mapped[dict | None] = mapped_column(JSON)  # {freq, time, weekdays, day}
    timezone: Mapped[str] = mapped_column(String(64))
    next_fire_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # UTC
    require_confirm: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | finished | cancelled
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
