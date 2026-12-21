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
    nag_interval_min: Mapped[int] = mapped_column(Integer, default=20)
    nag_max: Mapped[int] = mapped_column(Integer, default=1)
    city: Mapped[str | None] = mapped_column(String(64))
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    followups_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    weekly_preview: Mapped[bool] = mapped_column(Boolean, default=False)
    # 用户给助理起的名字、性格、头像；onboarded=False 时小程序先走首次设置
    agent_name: Mapped[str | None] = mapped_column(String(16))
    agent_style: Mapped[str] = mapped_column(String(16), default="gentle")  # gentle | crisp | witty
    user_title: Mapped[str | None] = mapped_column(String(16))  # 用户想被怎么称呼：老大、小王；空 = 不加称呼
    oa_tutorial: Mapped[int] = mapped_column(Integer, default=0)  # 服务号上手教程：0 没提过 8 提过 1-4 第几步 9 完成或跳过
    avatar: Mapped[str] = mapped_column(String(16), default="shiba")
    onboarded: Mapped[bool] = mapped_column(Boolean, default=False)
    privacy_version: Mapped[str | None] = mapped_column(String(32))
    privacy_accepted_at: Mapped[datetime | None] = mapped_column(DateTime)
    member_until: Mapped[datetime | None] = mapped_column(DateTime)  # 会员到期时间（UTC）；None 或已过期是免费用户
    member_expiry_reminded_until: Mapped[datetime | None] = mapped_column(DateTime)  # 已发过到期前提醒的 member_until（每周期最多 1 次）
    # 邀请：自己的邀请码；谁邀请的我（users.id）；我这一笔邀请奖励发过没有（双方各加天数，只发一次）
    ref_code: Mapped[str | None] = mapped_column(String(12), unique=True)
    referred_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    referral_rewarded: Mapped[bool] = mapped_column(Boolean, default=False)
    referral_count: Mapped[int] = mapped_column(Integer, default=0)  # 作为邀请人已经拿过几次奖励（有上限，注销被邀请人也不回退）
    calendar_token: Mapped[str | None] = mapped_column(String(40), unique=True)  # 订阅日历链接里的密钥；None 表示没开
    briefing_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # 每天早上做早报
    briefing_time: Mapped[str] = mapped_column(String(5), default="07:30")
    werun: Mapped[bool] = mapped_column(Boolean, default=False)  # 同步微信运动（用户授权并打开）
    werun_synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    step_goal: Mapped[int] = mapped_column(Integer, default=0)  # 每天步数目标，0 表示没设
    reflection_enabled: Mapped[bool] = mapped_column(Boolean, default=True)  # 晚间复盘
    reflection_time: Mapped[str] = mapped_column(String(5), default="21:30")
    last_reflection_on: Mapped[str | None] = mapped_column(String(10))  # 哪天试过问（用户时区），不管发没发出去
    reflection_sent_on: Mapped[str | None] = mapped_column(String(10))  # 哪天真的问出去了
    # 主动性
    proactive_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    quiet_start: Mapped[str] = mapped_column(String(5), default="23:00")
    quiet_end: Mapped[str] = mapped_column(String(5), default="08:00")
    last_proactive_at: Mapped[datetime | None] = mapped_column(DateTime)
    # 后台回顾、夜间整理的进度
    last_review_msg_id: Mapped[int] = mapped_column(Integer, default=0)
    last_review_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_consolidated_on: Mapped[str | None] = mapped_column(String(10))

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
    # 这条回复前调过的工具（名字、参数、结果，都截短）：带历史时按原来的格式还原，模型看得到「先调工具、再说办好了」
    tool_log: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Memory(Base):
    """记忆条目（第二层）：不全部进提示，每轮按相关度检索。画像（第一层）在 UserProfile。"""

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="fact")  # fact | preference | event | plan
    content: Mapped[str] = mapped_column(Text)
    importance: Mapped[int] = mapped_column(Integer, default=5)  # 1–10
    observed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime)  # 计划、事件过了这个时间就不再优先
    # 现实中什么时候开始成立、什么时候不再成立（新说法和它矛盾时由 memory.resolve 填上，不删）
    valid_from: Mapped[datetime | None] = mapped_column(DateTime)
    invalid_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | superseded | archived
    superseded_by: Mapped[int | None] = mapped_column(Integer)
    source_msg_id: Mapped[int | None] = mapped_column(Integer)
    embedding: Mapped[list | None] = mapped_column(JSON)
    # 检索词：写入时便宜模型配的别的叫法、上一级说法、相关场合（空格隔开）。没配向量服务也能按意思找回；为空的夜里补
    keywords: Mapped[str | None] = mapped_column(Text)
    # 第十四批：来源（从哪句话、哪封邮件、哪张图记下的）、范围（只和某件事/某个人有关）、用没用过、收起原因
    source: Mapped[str] = mapped_column(String(12), default="chat")  # chat | review | page | email | saved | doc | journal | photo | import
    source_text: Mapped[str] = mapped_column(String(200), default="")
    scope_type: Mapped[str] = mapped_column(String(8), default="")  # "" | space | goal | person
    scope_id: Mapped[int | None] = mapped_column(Integer)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    archived_reason: Mapped[str] = mapped_column(String(16), default="")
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
    # 开始前先叫一次：提前几分钟、那次说什么（该准备什么）、已经为哪一次叫过（等于那次的 next_fire_at）
    lead_min: Mapped[int] = mapped_column(Integer, default=0)
    lead_note: Mapped[str] = mapped_column(String(200), default="")
    lead_sent_for: Mapped[datetime | None] = mapped_column(DateTime)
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


class ChatRequest(Base):
    """小程序一次逻辑发送的持久去重记录；断线重试只取回结果，不重新执行工具。"""

    __tablename__ = "chat_requests"
    __table_args__ = (UniqueConstraint("user_id", "client_request_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_request_id: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="running", index=True)  # running | done | failed
    events: Mapped[list | None] = mapped_column(JSON)
    user_message_id: Mapped[int | None] = mapped_column(Integer)
    reply_message_id: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Attachment(Base):
    """用户发来的图片或文件。原文件过了保留期会删掉，提取出的文字留着。"""

    __tablename__ = "attachments"

    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # image | file | voice
    name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str | None] = mapped_column(String(500))  # 删掉原文件后为 None
    text: Mapped[str] = mapped_column(Text, default="")  # 提取出的文字或图片描述
    sec_status: Mapped[str] = mapped_column(String(16), default="pass")  # pass | pending | risky
    sec_trace_id: Mapped[str | None] = mapped_column(String(128), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class ListItem(Base):
    __tablename__ = "list_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    list_name: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(String(200))
    # 共享清单里的项：user_id 是谁加的，家人都能看能改
    shared_list_id: Mapped[int | None] = mapped_column(ForeignKey("shared_lists.id", ondelete="SET NULL"), index=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    due: Mapped[str | None] = mapped_column(String(10), index=True)  # 哪天做：用户时区的 YYYY-MM-DD，空 = 不定哪天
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
    """记事柴做过的事，给用户看、能撤销。ref 记撤销要用的东西。"""

    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(300))
    ref: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime)


class UserProfile(Base):
    """画像（第一层）：每轮都进提示，有字数上限。directives 是做事偏好，core 是长期事实。"""

    __tablename__ = "user_profiles"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    directives: Mapped[str] = mapped_column(Text, default="")
    core: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ProfileVersion(Base):
    """画像改动前的快照，夜间整理出错时可回滚。"""

    __tablename__ = "profile_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    directives: Mapped[str] = mapped_column(Text, default="")
    core: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ConversationSummary(Base):
    """更早对话的摘要；covered_until_id 之前的消息不再原文进提示。"""

    __tablename__ = "conversation_summaries"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    summary: Mapped[str] = mapped_column(Text, default="")
    covered_until_id: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class StandingIntent(Base):
    """事件约定：用户说到触发词时，把 note 提醒给模型。"""

    __tablename__ = "standing_intents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    triggers: Mapped[list] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(Text)
    fires: Mapped[int] = mapped_column(Integer, default=0)
    max_fires: Mapped[int] = mapped_column(Integer, default=3)
    cooldown_hours: Mapped[int] = mapped_column(Integer, default=24)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    state: Mapped[str] = mapped_column(String(16), default="armed")  # armed | done | cancelled | expired
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UserSkill(Base):
    """技能：内置技能的使用记录（builtin=True，正文在 app/skills/*.md），或从用户习惯里学来的流程。"""

    __tablename__ = "user_skills"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(120), default="")
    body_md: Mapped[str] = mapped_column(Text, default="")
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    state: Mapped[str] = mapped_column(String(16), default="active")  # active | stale | archived
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Task(Base):
    """后台任务：需要多步查资料、整理的事，在后台跑完再推结果。"""

    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued | running | done | failed | cancelled
    progress: Mapped[str] = mapped_column(String(200), default="")
    result: Mapped[str] = mapped_column(Text, default="")
    doc_id: Mapped[int | None] = mapped_column(Integer)  # 办完后结果存成的文档
    steps: Mapped[list | None] = mapped_column(JSON)  # 办事过程：[{at, kind, label, detail}]
    sources: Mapped[list | None] = mapped_column(JSON)  # 查过的来源：[{title, url, site}]
    plan: Mapped[dict | None] = mapped_column(JSON)  # 拆成几条线分头查：{"branches": [{id, title, status, steps_count, summary}]}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class InboxItem(Base):
    """主动消息发不出去（窗口关了、没有额度、免打扰）时先存这里，用户下次说话时带上。"""

    __tablename__ = "inbox_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)


class UsageDaily(Base):
    """每人每天的模型调用次数和 token 数，用来设上限、看成本。day 是用户时区的日期。"""

    __tablename__ = "usage_daily"
    __table_args__ = (UniqueConstraint("user_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))
    calls: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    messages: Mapped[int] = mapped_column(Integer, default=0)  # 用户当天发了几条消息（免费和会员的条数上限按这个算）


class PayOrder(Base):
    """买会员卡的一笔订单（小程序虚拟支付）。到账靠发货通知，通知丢了靠定时查单补上；同一笔只加一次天数。"""

    __tablename__ = "pay_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    out_trade_no: Mapped[str] = mapped_column(String(32), unique=True)
    product_id: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(Integer)  # 分
    env: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="created", index=True)  # created | paid | refunded | closed
    wx_order_id: Mapped[str] = mapped_column(String(64), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)  # 上次主动查单
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OrderArchive(Base):
    """注销账号时留下的交易记录：电子商务法要求自交易完成起保存不少于三年。
    只有订单本身（买了什么、多少钱、微信单号、什么时候付的），不连到任何用户，三年后夜里删掉。"""

    __tablename__ = "order_archive"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(Integer)  # 原来 pay_orders 里的编号
    out_trade_no: Mapped[str] = mapped_column(String(32), index=True)
    product_id: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[int] = mapped_column(Integer)  # 分
    env: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16))  # paid | refunded
    wx_order_id: Mapped[str] = mapped_column(String(64), default="")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    archived_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProductEvent(Base):
    """产品指标用的事件：只记谁、哪一类、什么时候，不存内容（app/stats.py 汇总）。400 天后夜里删。
    kind：self_check_fixed / self_check_unfixed（说办好了却没调工具，自查后补办成 / 仍没办）、
    memory_deleted（用户在记忆页删的）、memory_forgotten（在聊天里让它忘掉的）。"""

    __tablename__ = "product_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class LoginEvent(Base):
    """注册和登录记录（网络安全法：网络日志留存不少于六个月）。不设外键：注销以后也按期留存（编号改成负数，
    不会和复用这个编号的新用户混在一起），满 190 天夜里删。"""

    __tablename__ = "login_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(12))  # register | login
    channel: Mapped[str] = mapped_column(String(8), default="mp")
    ip: Mapped[str] = mapped_column(String(64), default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Goal(Base):
    """用户想达成的事，拆成几步跟踪进度。很久没进展时主动检查会来问一次。"""

    __tablename__ = "goals"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    why: Mapped[str] = mapped_column(Text, default="")
    target_date: Mapped[str | None] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | done | dropped
    checkin_days: Mapped[int] = mapped_column(Integer, default=7)  # 几天没进展就来问；0 不问
    note: Mapped[str] = mapped_column(Text, default="")  # 最近一次进展说明
    last_progress_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_checkin_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class GoalStep(Base):
    __tablename__ = "goal_steps"

    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    due: Mapped[str | None] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    position: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    done_at: Mapped[datetime | None] = mapped_column(DateTime)


class Document(Base):
    """它替用户写好的东西：请假条、邮件、纪要、行程、后台任务的调研结果。"""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(16), default="other")  # letter | note | plan | report | form | other
    content: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16), default="chat")  # chat | task
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class SavedItem(Base):
    """收藏：转发的文章、链接、图片、文件、随手记。存摘要和全文，之后能按意思找回、拿来回答问题。"""

    __tablename__ = "saved_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8), default="link")  # link | image | file | note
    title: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str | None] = mapped_column(String(1000))
    source: Mapped[str] = mapped_column(String(100), default="")  # 公众号名或网站域名
    summary: Mapped[str] = mapped_column(Text, default="")
    content: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list | None] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(String(500), default="")
    attachment_id: Mapped[int | None] = mapped_column(ForeignKey("attachments.id", ondelete="SET NULL"))
    cover: Mapped[str | None] = mapped_column(String(1000))  # 文章的封面图（og:image）
    embedding: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Person(Base):
    """用户身边的人：称呼、关系、生日和纪念日（支持农历）、喜好近况、上次联系。"""

    __tablename__ = "people"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    relation: Mapped[str] = mapped_column(String(16), default="")
    aliases: Mapped[list | None] = mapped_column(JSON)
    dates: Mapped[list | None] = mapped_column(JSON)  # [{label, date: MM-DD | YYYY-MM-DD, lunar}]
    notes: Mapped[str] = mapped_column(Text, default="")  # 一行一条
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime)
    contact_every_days: Mapped[int] = mapped_column(Integer, default=0)
    phone: Mapped[str] = mapped_column(String(32), default="")
    address: Mapped[str] = mapped_column(String(200), default="")
    lat: Mapped[float | None] = mapped_column(Float)  # 地址的坐标（配了地图服务才有），导航用
    lon: Mapped[float | None] = mapped_column(Float)
    reminded: Mapped[dict | None] = mapped_column(JSON)  # 主动检查提过哪些日子，如 {"生日:2026-11-16": true}
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MailAccount(Base):
    """连上的邮箱（每人一个）。授权码加密保存；邮件正文不入库。"""

    __tablename__ = "mail_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    address: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(16), default="")
    imap_host: Mapped[str] = mapped_column(String(100))
    imap_port: Mapped[int] = mapped_column(Integer, default=993)
    smtp_host: Mapped[str] = mapped_column(String(100))
    smtp_port: Mapped[int] = mapped_column(Integer, default=465)
    secret_enc: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), default="ok")  # ok | error
    last_error: Mapped[str] = mapped_column(String(200), default="")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    digest: Mapped[bool] = mapped_column(Boolean, default=True)
    digest_time: Mapped[str] = mapped_column(String(5), default="08:30")
    can_send: Mapped[bool] = mapped_column(Boolean, default=False)  # 默认只读；打开后才能在用户点头后发信
    last_digest_on: Mapped[str | None] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    last_seen_uid: Mapped[int] = mapped_column(Integer, default=0)
    auto_seen_uid: Mapped[int] = mapped_column(Integer, default=0)  # 自动化看过的最新一封（和每日整理分开记）
    auto_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Space(Base):
    """专属页面（参考 Muse Spaces）：它按用户的话搭的页面，静态块存在 blocks 里，live 块每次打开时实时取数。"""

    __tablename__ = "spaces"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(40))
    icon: Mapped[str] = mapped_column(String(16), default="star")
    description: Mapped[str] = mapped_column(String(200), default="")
    blocks: Mapped[list | None] = mapped_column(JSON)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Budget(Base):
    """每月预算。category 为「总」表示总预算。alerted 记这个月提醒过的档位，如 2026-11:80。"""

    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("user_id", "category"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(16))
    amount_cents: Mapped[int] = mapped_column(Integer)
    alerted: Mapped[str] = mapped_column(String(16), default="")


class Bill(Base):
    """固定支出、会员订阅、账单：到期前提醒，自动续费的到期自动顺延并记账。"""

    __tablename__ = "bills"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    amount_cents: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(16), default="其他")
    cycle: Mapped[str] = mapped_column(String(8), default="monthly")  # monthly | yearly | weekly
    next_due: Mapped[str] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    anchor_day: Mapped[int] = mapped_column(Integer, default=1)  # 每月几号（顺延时用，避免 31 号被小月挤成 30 号后回不去）
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=False)
    remind_days_before: Mapped[int] = mapped_column(Integer, default=1)
    note: Mapped[str] = mapped_column(String(200), default="")
    last_reminded: Mapped[str | None] = mapped_column(String(10))  # 提醒过的那一期的 next_due
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Family(Base):
    """家庭：成员共享清单。每人最多属于一个家庭。"""

    __tablename__ = "families"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(20), default="我们家")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    invite_token: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FamilyMember(Base):
    __tablename__ = "family_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    label: Mapped[str] = mapped_column(String(16), default="")  # 家人怎么称呼这个人，如「老婆」
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SharedList(Base):
    __tablename__ = "shared_lists"
    __table_args__ = (UniqueConstraint("family_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    family_id: Mapped[int] = mapped_column(ForeignKey("families.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Briefing(Base):
    """每天的早报：几页卡片的数据（生成时取好，当天不变）和它写的开场白。"""

    __tablename__ = "briefings"
    __table_args__ = (UniqueConstraint("user_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    intro: Mapped[str] = mapped_column(String(300), default="")
    slides: Mapped[list | None] = mapped_column(JSON)
    pushed: Mapped[bool] = mapped_column(Boolean, default=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Idea(Base):
    """它根据记着的事主动想到、可以替用户办的事（参考 Muse 的 Ideas）。用户点「好」就开始办。"""

    __tablename__ = "ideas"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(40))
    why: Mapped[str] = mapped_column(String(120), default="")
    prompt: Mapped[str] = mapped_column(Text)  # 用户点「好」时，相当于用户对它说的这句话
    feature: Mapped[str] = mapped_column(String(16), default="remind")
    kind: Mapped[str] = mapped_column(String(8), default="chat")  # task 放后台办 | chat 在聊天里接着办
    status: Mapped[str] = mapped_column(String(12), default="new", index=True)  # new | accepted | dismissed | expired
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)


class Automation(Base):
    """自动化：「当……就……」。触发了就排一次 AutomationRun，后台作业按 action 去办。"""

    __tablename__ = "automations"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(60))
    trigger: Mapped[dict] = mapped_column(JSON)  # {"type": email|expense|saved|schedule, ...条件}
    action: Mapped[str] = mapped_column(Text)  # 用户定的规则，原话或整理过的一句话
    tools: Mapped[list | None] = mapped_column(JSON)  # 这条自动化里允许改数据的工具
    state: Mapped[dict | None] = mapped_column(JSON)  # web_change：{"value", "number", "checked_at"}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # 定时触发的下次时间（UTC）
    runs: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AutomationRun(Base):
    """自动化的一次运行。触发时只记一条 queued，模型调用放到后台作业里，不拖慢触发它的那次操作。"""

    __tablename__ = "automation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    automation_id: Mapped[int] = mapped_column(ForeignKey("automations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued | running | done | failed | skipped
    trigger_text: Mapped[str] = mapped_column(String(200), default="")
    payload: Mapped[dict | None] = mapped_column(JSON)  # 触发它的东西：邮件摘要、那笔账、那条收藏
    dedupe: Mapped[str] = mapped_column(String(120), default="")  # 同一封邮件、同一笔账只触发一次
    summary: Mapped[str] = mapped_column(Text, default="")
    actions: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class ToolCall(Base):
    """每次工具调用记一行：用了什么、成没成、多久。给「它会做的事」页的统计和排查用，保留 30 天。"""

    __tablename__ = "tool_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class StepDay(Base):
    """微信运动：每天的步数。只能在用户打开小程序时同步（服务端拿不到），所以总是最近 30 天里同步过的那些。"""

    __tablename__ = "step_days"
    __table_args__ = (UniqueConstraint("user_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))  # 用户时区的 YYYY-MM-DD
    steps: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JournalEntry(Base):
    """日记：一天一篇。晚间复盘时在聊天里聊出来的（它整理），或用户在日记页自己写的。"""

    __tablename__ = "journal_entries"
    __table_args__ = (UniqueConstraint("user_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))
    mood: Mapped[int | None] = mapped_column(Integer)  # 1 很差 … 5 很好
    text: Mapped[str] = mapped_column(Text, default="")
    highlights: Mapped[list | None] = mapped_column(JSON)
    source: Mapped[str] = mapped_column(String(8), default="chat")  # chat | page
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Topic(Base):
    """关注的话题：每天早上搜一次、挑几条新的，进早报。"""

    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(40))
    query: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    latest: Mapped[dict | None] = mapped_column(JSON)  # {"at": ISO(UTC), "items": [{title, summary, url, site}]}
    seen_urls: Mapped[list | None] = mapped_column(JSON)  # 最近给过的链接，不重复给
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Trace(Base):
    """一次完整的运行（一轮对话、一个后台任务、一次自动化、一份早报……）：调了几次模型、多少 token、多久、哪步出错。
    明细在 TraceSpan。保留 14 天，用 scripts/traces.py 看。"""

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # chat | task | automation | briefing | review | …
    title: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(8), default="ok")  # ok | error
    error: Mapped[str] = mapped_column(String(300), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    tokens_cached: Mapped[int] = mapped_column(Integer, default=0)  # 输入里命中服务商缓存的
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False)


class TraceSpan(Base):
    __tablename__ = "trace_spans"

    id: Mapped[int] = mapped_column(primary_key=True)
    trace_id: Mapped[str] = mapped_column(ForeignKey("traces.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # llm | tool
    name: Mapped[str] = mapped_column(String(80))  # 模型名 / 工具名
    provider: Mapped[str] = mapped_column(String(16), default="")  # llm：primary | fallback
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    detail: Mapped[str] = mapped_column(String(300), default="")  # 出错原因、工具参数摘要
    offset_ms: Mapped[int] = mapped_column(Integer, default=0)  # 离这次运行开始多久


class HealthMetric(Base):
    """健康指标：体重、血压、血糖、心率、睡眠、体温。只做记录，不做诊断。"""

    __tablename__ = "health_metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12), index=True)
    value: Mapped[float] = mapped_column(Float)
    value2: Mapped[float | None] = mapped_column(Float)  # 血压的舒张压
    measured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LabReport(Base):
    """体检单、化验单：拍照或 PDF，看图模型抄出指标、标出高低，再写一段白话解读。"""

    __tablename__ = "lab_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(60), default="")
    date: Mapped[str] = mapped_column(String(10), default="")
    attachment_id: Mapped[int | None] = mapped_column(Integer)
    items: Mapped[list | None] = mapped_column(JSON)  # [{name, value, unit, ref, flag}]
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Meal(Base):
    """一餐：吃了什么、大概多少热量（模型估的，参考用）。"""

    __tablename__ = "meals"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    meal: Mapped[str] = mapped_column(String(10), default="snack")  # breakfast | lunch | dinner | snack
    items: Mapped[list | None] = mapped_column(JSON)  # [{name, amount, kcal}]
    kcal: Mapped[int] = mapped_column(Integer, default=0)
    attachment_id: Mapped[int | None] = mapped_column(Integer)
    eaten_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Medication(Base):
    """在吃的药：每天几点吃，对应几条每日提醒；停了就取消提醒。"""

    __tablename__ = "medications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    dose: Mapped[str] = mapped_column(String(40), default="")
    times: Mapped[list | None] = mapped_column(JSON)  # ["08:00", "20:00"]
    reminder_ids: Mapped[list | None] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Recording(Base):
    """录音纪要：小程序分段录（每段最长 10 分钟）、上传，录完后台转文字、整理成要点、决定、待办。"""

    __tablename__ = "recordings"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(12), default="recording", index=True)  # recording | processing | done | failed
    expected_parts: Mapped[int | None] = mapped_column(Integer)
    segments: Mapped[list | None] = mapped_column(JSON)  # [{attachment_id, seconds, ordinal, client_segment_id}]
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    transcript: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[dict | None] = mapped_column(JSON)  # {points, decisions, todos: [{title, due, owner}]}
    doc_id: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)



class FocusSession(Base):
    """专注：从一件待办（或随手起个名字）开始，定好分钟数；结束时问做完没有。
    running 进行中 → done 到点或提前结束 / cancelled 放弃。到点那一刻另有一条提醒（reminder_id），用户离开小程序也能收到。"""

    __tablename__ = "focus_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("list_items.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    planned_min: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    actual_min: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | cancelled
    reminder_id: Mapped[int | None] = mapped_column(Integer)


class ReferralClaim(Base):
    """领过邀请奖励的微信号（只存加了密钥的单向哈希，注销账号也不删）：同一个微信号注销重来，不能再领、也不能再让邀请人加天数。"""

    __tablename__ = "referral_claims"

    id: Mapped[int] = mapped_column(primary_key=True)
    wx_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
