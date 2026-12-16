"""记事柴做过的事：每次工具产生 action 时记一条，给用户看、能撤销。"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Activity, Expense, Habit, HabitCheckin, Invite, ListItem, Memory, Reminder, User
from ..reminders.schedule import next_fire
from ..timeutil import iso_local, utcnow

log = logging.getLogger(__name__)


def _reminder_label(r: dict) -> str:
    when = r.get("repeat_text") or (r.get("next_fire_at") or "")[5:16].replace("T", " ")
    return f"{r.get('title', '')}（{when}）" if when else r.get("title", "")


def describe(action: dict) -> tuple[str, str, dict | None] | None:
    """action → (kind, 给人看的文字, 撤销用的 ref)；不记录的返回 None。"""
    t = action.get("type")
    r = action.get("reminder") or {}
    o = action.get("occurrence") or {}
    m = action.get("memory") or {}
    if t == "reminder_created":
        return t, f"设了提醒：{_reminder_label(r)}", {"reminder_id": r.get("id")}
    if t == "reminder_updated":
        return t, f"改了提醒：{_reminder_label(r)}", None
    if t == "reminder_cancelled":
        return t, f"取消了提醒：{r.get('title', '')}", {"reminder_id": r.get("id")}
    if t == "followup_scheduled":
        return t, f"约好到时来问：{r.get('title', '')}", {"reminder_id": r.get("id")}
    if t == "watch_created":
        return t, f"开始盯着：{r.get('title', '')}", {"reminder_id": r.get("id")}
    if t == "occurrence_confirmed":
        return t, f"记为已完成：{o.get('title', '')}", None
    if t == "memory_saved":
        return t, f"记住了：{m.get('content', '')}", {"memory_id": m.get("id")}
    if t == "memory_forgotten":
        return t, f"忘掉了：{m.get('content', '')}", {"content": m.get("content", "")}
    if t == "list_changed":
        name = action.get("list", "")
        if action.get("added"):
            return "list_added", f"加进「{name}」：{'、'.join(action['added'])}", {"item_ids": action.get("added_ids") or []}
        if action.get("done"):
            return "list_done", f"在「{name}」里勾掉：{'、'.join(action['done'])}", {"item_ids": action.get("done_ids") or []}
        if action.get("removed"):
            return "list_removed", f"从「{name}」删掉：{'、'.join(action['removed'])}", {"list": name, "contents": action["removed"]}
        if action.get("updated"):
            return "list_updated", f"修改「{name}」：{'、'.join(action['updated'])}", None
        if action.get("merged"):
            mg = action["merged"]
            return "list_merged", f"合并任务为「{mg.get('kept', '')}」（去重 {len(mg.get('removed') or [])} 条）", None
        return None
    if t == "expense_added":
        e = action.get("expense") or {}
        return t, f"记了一笔：{e.get('category', '')} {e.get('amount', 0):g} 元 {e.get('note', '')}".strip(), {"expense_id": e.get("id")}
    if t == "habit_created":
        h = action.get("habit") or {}
        return t, f"新习惯：{h.get('name', '')}", {"habit_id": h.get("id")}
    if t == "habit_checked":
        h = action.get("habit") or {}
        return t, f"打卡：{h.get('name', '')}", {"habit_id": h.get("id"), "day": action.get("day")}
    if t == "profile_updated":
        sec = action.get("section")
        title = "你希望它怎么做事" if sec == "directives" else "关于你"
        return t, f"更新了「{title}」", {"section": sec, "previous": action.get("previous", "")}
    if t == "intent_created":
        i = action.get("intent") or {}
        return t, f"记下约定：说到{'、'.join(i.get('triggers') or [])}时提醒「{i.get('note', '')}」", {"intent_id": i.get("id")}
    if t == "skill_saved":
        k = action.get("skill") or {}
        return t, f"学会了：{k.get('name', '')}", {"name": k.get("name")}
    if t == "task_started":
        k = action.get("task") or {}
        return t, f"放到后台办：{k.get('goal', '')[:60]}", {"task_id": k.get("id")}
    if t == "invite_created":
        i = action.get("invite") or {}
        return t, f"帮你给{i.get('for_label', '')}设提醒：{i.get('title', '')}", {"token": i.get("token")}
    if t == "goal_created":
        g = action.get("goal") or {}
        return t, f"定了目标：{g.get('title', '')}（{g.get('total', 0)} 步）", {"goal_id": g.get("id")}
    if t == "goal_updated":
        g = action.get("goal") or {}
        if action.get("status_changed"):
            word = {"done": "完成了", "dropped": "放弃了", "active": "重新开始"}.get(g.get("status"), "改了")
            return t, f"目标{word}：{g.get('title', '')}", None
        if action.get("done"):
            return t, f"「{g.get('title', '')}」完成：{'、'.join(action['done'])}（{g.get('done')}/{g.get('total')}）", None
        return None
    if t == "doc_saved":
        d = action.get("doc") or {}
        if action.get("updated"):
            return "doc_updated", f"改了文档：{d.get('title', '')}", {"doc_id": d.get("id"), **(action.get("_previous") or {})}
        return "doc_created", f"写好文档：{d.get('title', '')}", {"doc_id": d.get("id")}
    if t == "space_created":
        sp = action.get("space") or {}
        return t, f"搭了专属页面：{sp.get('title', '')}", {"space_id": sp.get("id")}
    if t == "space_updated":
        sp = action.get("space") or {}
        ch = "；".join(action.get("changes") or [])
        return t, f"改了「{sp.get('title', '')}」页面" + (f"：{ch}" if ch else ""), None
    if t == "budget_set":
        b = action.get("budget") or {}
        name = "总预算" if b.get("category") == "总" else f"{b.get('category', '')}预算"
        return t, f"设了{name}：每月 {b.get('amount', 0):g} 元", None
    if t == "bill_saved":
        b = action.get("bill") or {}
        text = f"{b.get('name', '')} {b.get('cycle_text', '')} {b.get('amount', 0):g} 元"
        if action.get("created"):
            return "bill_created", f"记下固定支出：{text}", {"bill_id": b.get("id")}
        return t, f"改了固定支出：{text}", None
    if t == "list_shared":
        return t, f"「{action.get('list', '')}」和家人共享了", None
    if t == "item_saved":
        it = action.get("item") or {}
        return t, f"存进收藏：{it.get('title', '')}", {"item_id": it.get("id")}
    if t == "person_saved":
        p = action.get("person") or {}
        if action.get("created"):
            return "person_created", f"记下了{p.get('name', '')}" + (f"：{'；'.join(action.get('changes') or [])}" if action.get("changes") else ""), {"person_id": p.get("id")}
        if action.get("changes"):
            return t, f"记在{p.get('name', '')}名下：{'；'.join(action['changes'])}", None
        return None
    if t == "image_created":
        return t, f"做了一张图：{(action.get('prompt') or '')[:40]}", None
    if t == "email_sent":
        return t, f"发了邮件给 {action.get('to', '')}：{action.get('subject', '')}", None
    if t == "health_logged":
        m = action.get("metric") or {}
        return t, f"记下{m.get('name', '')}：{m.get('text', '')}", {"metric_id": m.get("id")}
    if t == "meal_logged":
        m = action.get("meal") or {}
        return t, f"记下{m.get('meal_text', '')}：{'、'.join(x.get('name', '') for x in (m.get('items') or [])[:3])}（约 {m.get('kcal', 0)} 千卡）", {"meal_id": m.get("id")}
    if t == "lab_report_saved":
        r = action.get("report") or {}
        return t, f"存了体检单：{r.get('title', '')}，{r.get('abnormal_count', 0)} 项超出参考范围", {"report_id": r.get("id")}
    if t == "medication_added":
        m = action.get("medication") or {}
        return t, f"记下在吃的药：{m.get('name', '')}，每天 {'、'.join(m.get('times') or [])}", {"medication_id": m.get("id")}
    if t == "medication_stopped":
        return t, f"停了药：{(action.get('medication') or {}).get('name', '')}", None
    if t == "journal_saved":
        e = action.get("entry") or {}
        return t, f"记进 {e.get('day_text', '')} 的日记：{(e.get('text') or '')[-40:]}", {
            "entry_id": e.get("id"), "created": bool(action.get("created")), "previous": action.get("_previous")}
    if t == "topic_followed":
        tp = action.get("topic") or {}
        return t, f"开始关注：{tp.get('title', '')}", {"topic_id": tp.get("id")}
    if t == "topic_unfollowed":
        return t, f"不再关注：{(action.get('topic') or {}).get('title', '')}", None
    if t == "automation_created":
        a = action.get("automation") or {}
        return t, f"建了自动化：{a.get('title', '')}（{a.get('trigger_text', '')}）", {"automation_id": a.get("id")}
    if t == "automation_updated":
        a = action.get("automation") or {}
        return t, f"{'改了' if a.get('enabled') else '暂停了'}自动化：{a.get('title', '')}", None
    if t == "automation_deleted":
        return t, f"删了自动化：{action.get('title', '')}", None
    if t == "mcp_called":
        tool = (action.get("tool") or "").removeprefix(f"mcp_{action.get('server', '')}_")
        return t, f"通过外部服务 {action.get('server', '')} 办了：{tool}", None
    return None


async def record(s: AsyncSession, user: User, action: dict) -> Activity | None:
    """记一条「做过的事」，返回它（聊天卡片上的「撤销」要用它的编号）；不记录的返回 None。"""
    d = describe(action)
    if d is None:
        return None
    kind, label, ref = d
    a = Activity(user_id=user.id, kind=kind, label=label[:300], ref=ref)
    s.add(a)
    await s.flush()
    return a


UNDOABLE = {
    "reminder_created", "reminder_cancelled", "followup_scheduled", "watch_created", "memory_saved",
    "memory_forgotten", "list_added", "list_done", "list_removed", "expense_added", "habit_created",
    "habit_checked", "invite_created", "profile_updated", "intent_created", "skill_saved", "task_started",
    "goal_created", "doc_created", "doc_updated", "item_saved", "person_created", "space_created", "bill_created",
    "automation_created", "journal_saved", "topic_followed", "health_logged", "meal_logged", "lab_report_saved",
    "medication_added",
}


def activity_out(a: Activity, tz: str) -> dict:
    return {
        "id": a.id,
        "kind": a.kind,
        "label": a.label,
        "created_at": iso_local(a.created_at, tz),
        "undoable": a.kind in UNDOABLE and a.undone_at is None and bool(a.ref),
        "undone": a.undone_at is not None,
    }


async def undo(s: AsyncSession, user: User, a: Activity) -> None:
    """撤销；做不到时抛 ValueError（文字给用户看）。"""
    if a.undone_at is not None:
        return
    if a.kind not in UNDOABLE or not a.ref:
        raise ValueError("这件事撤销不了")
    ref = a.ref

    async def own(model, obj_id):
        obj = await s.get(model, obj_id) if obj_id else None
        if obj is None or getattr(obj, "user_id", None) != user.id:
            raise ValueError("要撤销的东西已经不在了")
        return obj

    k = a.kind
    if k in ("reminder_created", "followup_scheduled", "watch_created"):
        r = await own(Reminder, ref.get("reminder_id"))
        r.status, r.next_fire_at = "cancelled", None
    elif k == "reminder_cancelled":
        r = await own(Reminder, ref.get("reminder_id"))
        if r.repeat:
            r.status, r.next_fire_at = "active", next_fire(r.repeat, r.timezone, utcnow())
        elif r.at and r.at > utcnow():
            r.status, r.next_fire_at = "active", r.at
        else:
            raise ValueError("那个时间已经过了，恢复不了")
    elif k == "memory_saved":
        await s.delete(await own(Memory, ref.get("memory_id")))
    elif k == "memory_forgotten":
        s.add(Memory(user_id=user.id, content=ref.get("content", "")))
    elif k in ("list_added", "list_done"):
        from . import records

        for i in ref.get("item_ids") or []:
            item = await s.get(ListItem, i)
            if item is None or not await records.can_edit(s, user, item):
                continue  # 已经不在了，或者已经退出了那个家庭
            if k == "list_added":
                await s.delete(item)
            else:
                item.done, item.done_at = False, None
    elif k == "list_removed":
        from . import records

        # 按清单名加回去：那是共享清单的话会自动回到共享清单里
        await records.add_items(s, user, ref.get("list") or "待办", ref.get("contents") or [])
    elif k == "expense_added":
        await s.delete(await own(Expense, ref.get("expense_id")))
    elif k == "habit_created":
        h = await own(Habit, ref.get("habit_id"))
        h.archived = True
        from . import records

        await records.set_habit_reminder(s, user, h, None)
    elif k == "habit_checked":
        from sqlalchemy import delete

        await s.execute(
            delete(HabitCheckin).where(
                HabitCheckin.habit_id == ref.get("habit_id"), HabitCheckin.user_id == user.id,
                HabitCheckin.day == ref.get("day"),
            )
        )
    elif k == "profile_updated":
        from . import memory as mem

        await mem.update_profile(s, user, ref.get("section"), full_text=ref.get("previous", ""), reason="undo")
    elif k == "intent_created":
        from ..models import StandingIntent

        i = await own(StandingIntent, ref.get("intent_id"))
        i.state = "cancelled"
    elif k == "skill_saved":
        from sqlalchemy import select

        from ..models import UserSkill

        r = (await s.execute(select(UserSkill).where(UserSkill.user_id == user.id, UserSkill.name == ref.get("name")))).scalar_one_or_none()
        if r is None:
            raise ValueError("要撤销的东西已经不在了")
        r.state = "archived"
    elif k in ("health_logged", "meal_logged", "lab_report_saved"):
        from ..models import HealthMetric, LabReport, Meal

        model, key = {"health_logged": (HealthMetric, "metric_id"), "meal_logged": (Meal, "meal_id"),
                      "lab_report_saved": (LabReport, "report_id")}[k]
        await s.delete(await own(model, ref.get(key)))
    elif k == "medication_added":
        from ..models import Medication
        from . import health

        await health.stop_medication(s, user, await own(Medication, ref.get("medication_id")))
    elif k == "journal_saved":
        from ..models import JournalEntry

        e = await own(JournalEntry, ref.get("entry_id"))
        from datetime import timedelta

        if e.updated_at and a.created_at and e.updated_at > a.created_at + timedelta(seconds=5):
            raise ValueError("这篇日记之后又改过，撤销会把后来的也弄丢；去日记页直接改吧")
        prev = ref.get("previous")
        if ref.get("created") or not prev:
            await s.delete(e)
        else:
            e.mood, e.text, e.highlights = prev.get("mood"), prev.get("text") or "", prev.get("highlights") or []
    elif k == "topic_followed":
        from ..models import Topic

        await s.delete(await own(Topic, ref.get("topic_id")))
    elif k == "automation_created":
        from ..models import Automation

        await s.delete(await own(Automation, ref.get("automation_id")))
    elif k == "task_started":
        from ..models import Task

        t = await own(Task, ref.get("task_id"))
        if t.status in ("queued", "running"):
            t.status, t.progress, t.finished_at = "cancelled", "已取消", utcnow()
    elif k == "space_created":
        from ..models import Space

        await s.delete(await own(Space, ref.get("space_id")))
    elif k == "bill_created":
        from ..models import Bill

        await s.delete(await own(Bill, ref.get("bill_id")))
    elif k == "item_saved":
        from ..models import SavedItem

        await s.delete(await own(SavedItem, ref.get("item_id")))
    elif k == "person_created":
        from ..models import Person

        await s.delete(await own(Person, ref.get("person_id")))
    elif k == "goal_created":
        from ..models import Goal

        await s.delete(await own(Goal, ref.get("goal_id")))
    elif k == "doc_created":
        from ..models import Document

        await s.delete(await own(Document, ref.get("doc_id")))
    elif k == "doc_updated":
        from ..models import Document

        d = await own(Document, ref.get("doc_id"))
        d.title, d.content, d.updated_at = ref.get("title") or d.title, ref.get("content") or d.content, utcnow()
    elif k == "invite_created":
        from sqlalchemy import select

        inv = (await s.execute(select(Invite).where(Invite.token == ref.get("token")))).scalar_one_or_none()
        if inv is None or inv.from_user_id != user.id:
            raise ValueError("要撤销的东西已经不在了")
        if inv.status == "accepted" and inv.reminder_id:
            r = await s.get(Reminder, inv.reminder_id)
            if r:
                r.status, r.next_fire_at = "cancelled", None
        inv.status = "expired"
    a.undone_at = utcnow()
    await s.flush()
