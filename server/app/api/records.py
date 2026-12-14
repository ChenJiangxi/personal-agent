"""记录页：清单、账本、习惯。"""

from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Expense, Habit, ListItem, User
from ..services import records, safety
from ..timeutil import UTC, utcnow
from .deps import current_user, get_session

router = APIRouter()


# ---------- 清单 ----------

@router.get("/lists/day")
async def list_day(day: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), user: User = Depends(current_user),
                   s: AsyncSession = Depends(get_session)):
    """某一天要做的，按用户的分组。看今天时带上最近一周没做完的。"""
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "日期不对") from None
    today = records.today_str(user)
    return {"day": day, "groups": await records.todo_day(s, user, day, carry_over=day == today)}


@router.get("/lists")
async def get_lists(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"lists": await records.lists_overview(s, user)}


class ItemIn(BaseModel):
    list: str = Field(min_length=1, max_length=32)
    content: str = Field(min_length=1, max_length=200)
    due: str | None = Field(default=None, max_length=10)  # YYYY-MM-DD


@router.post("/lists/items")
async def add_item(body: ItemIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.list, body.content, scene=2)
    try:
        due = records.parse_due(body.due, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    items = await records.add_items(s, user, body.list, [body.content], due=due)
    await s.commit()
    return records.list_item_out(items[0], user.timezone)


class ItemPatch(BaseModel):
    done: bool | None = None
    content: str | None = Field(default=None, max_length=200)
    due: str | None = Field(default=None, max_length=10)  # YYYY-MM-DD；空字符串 = 不定哪天


async def _item(s, user, item_id) -> ListItem:
    i = await s.get(ListItem, item_id)
    if i is None or not await records.can_edit(s, user, i):
        raise HTTPException(404, "找不到这一项")
    return i


@router.patch("/lists/items/{item_id}")
async def patch_item(item_id: int, body: ItemPatch, user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    i = await _item(s, user, item_id)
    if body.done is not None:
        i.done, i.done_at = body.done, (utcnow() if body.done else None)
    if body.content:
        await safety.enforce_user_text(user, body.content, scene=2)
        i.content = body.content.strip()
    if body.due is not None:
        try:
            i.due = records.parse_due(body.due, user)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
    await s.commit()
    return records.list_item_out(i, user.timezone)


@router.delete("/lists/items/{item_id}")
async def delete_item(item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _item(s, user, item_id))
    await s.commit()
    return {"ok": True}


# ---------- 账本 ----------

@router.get("/expenses")
async def get_expenses(month: str | None = Query(default=None, pattern=r"^\d{4}-\d{1,2}$"),
                       user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    label, start, end = records.month_range(user, month)
    return {"month": label, **await records.expense_summary(s, user, start, end)}


class ExpenseIn(BaseModel):
    amount: float = Field(gt=0, le=1_000_000)
    category: str = "其他"
    note: str = Field(default="", max_length=200)
    spent_at: datetime | None = None


@router.post("/expenses")
async def add_expense(body: ExpenseIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.category, body.note, scene=2)
    spent = None
    if body.spent_at:
        spent = body.spent_at.astimezone(UTC).replace(tzinfo=None) if body.spent_at.tzinfo else body.spent_at
    e = await records.add_expense(s, user, body.amount, body.category, body.note, spent)
    await s.commit()
    return records.expense_out(e, user.timezone)


@router.delete("/expenses/{expense_id}")
async def delete_expense(expense_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    e = await s.get(Expense, expense_id)
    if e is None or e.user_id != user.id:
        raise HTTPException(404, "找不到这笔账")
    await s.delete(e)
    await s.commit()
    return {"ok": True}


# ---------- 习惯 ----------

@router.get("/habits")
async def get_habits(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = (
        await s.execute(
            select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)).order_by(Habit.created_at)
        )
    ).scalars().all()
    return {"items": [await records.habit_out(s, user, h) for h in rows]}


class HabitIn(BaseModel):
    name: str = Field(min_length=1, max_length=32)
    remind_time: str | None = Field(default=None, pattern=r"^\d{1,2}:\d{2}$")


@router.post("/habits")
async def create_habit(body: HabitIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.name, scene=2)
    h = await records.create_habit(s, user, body.name, body.remind_time)
    await s.commit()
    return await records.habit_out(s, user, h)


async def _habit(s, user, habit_id) -> Habit:
    h = await s.get(Habit, habit_id)
    if h is None or h.user_id != user.id or h.archived:
        raise HTTPException(404, "找不到这个习惯")
    return h


@router.post("/habits/{habit_id}/checkin")
async def checkin(habit_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    h = await _habit(s, user, habit_id)
    await records.checkin(s, user, h)
    await s.commit()
    return await records.habit_out(s, user, h)


@router.delete("/habits/{habit_id}")
async def delete_habit(habit_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    h = await _habit(s, user, habit_id)
    h.archived = True
    await records.set_habit_reminder(s, user, h, None)
    await s.commit()
    return {"ok": True}
