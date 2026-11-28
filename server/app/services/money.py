"""钱：每月预算、固定支出（房租、会员、保险……）。花费本身还在 records 的记账里。"""

import calendar
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Bill, Budget, Expense, User
from ..timeutil import WEEKDAY_CN, now_local
from . import records

TOTAL = "总"
CYCLES = {"monthly": "每月", "yearly": "每年", "weekly": "每周"}
MAX_BILLS = 50


def _yuan(cents: int) -> float:
    return round((cents or 0) / 100, 2)


def _cents(amount) -> int:
    try:
        v = round(float(amount) * 100)
    except (TypeError, ValueError):
        raise ValueError("金额要是数字") from None
    if v < 0 or v > 10_000_000_00:
        raise ValueError("金额不对")
    return int(v)


def _today(user: User) -> date:
    return now_local(user.timezone).date()


def day_text(d: date) -> str:
    return f"{d.month}月{d.day}日（周{WEEKDAY_CN[d.weekday()]}）"


# ---------- 预算 ----------

async def month_spent(s: AsyncSession, user: User) -> dict[str, int]:
    """本月各分类花了多少（分），另有 TOTAL。"""
    _, start, end = records.month_range(user, None)
    rows = (
        await s.execute(
            select(Expense.category, func.sum(Expense.amount_cents))
            .where(Expense.user_id == user.id, Expense.spent_at >= start, Expense.spent_at < end)
            .group_by(Expense.category)
        )
    ).all()
    out = {c: int(v or 0) for c, v in rows}
    out[TOTAL] = sum(out.values())
    return out


def budget_out(b: Budget, spent: dict[str, int]) -> dict:
    used = spent.get(b.category, 0)
    pct = round(used * 100 / b.amount_cents) if b.amount_cents else 0
    return {"category": b.category, "amount": _yuan(b.amount_cents), "spent": _yuan(used), "pct": pct,
            "over": used > b.amount_cents}


async def budgets(s: AsyncSession, user: User) -> list[Budget]:
    rows = (await s.execute(select(Budget).where(Budget.user_id == user.id))).scalars().all()
    return sorted(rows, key=lambda b: (b.category != TOTAL, b.category))


async def set_budget(s: AsyncSession, user: User, category: str, amount) -> Budget | None:
    category = (category or TOTAL).strip()[:16] or TOTAL
    if category in ("全部", "总共", "每月", "总预算"):
        category = TOTAL
    if category != TOTAL and category not in records.CATEGORIES:
        raise ValueError(f"预算分类要用记账的分类：{'、'.join(records.CATEGORIES)}，或者「总」")
    cents = _cents(amount)
    b = (
        await s.execute(select(Budget).where(Budget.user_id == user.id, Budget.category == category))
    ).scalar_one_or_none()
    if cents == 0:
        if b is not None:
            await s.delete(b)
        return None
    if b is None:
        b = Budget(user_id=user.id, category=category, amount_cents=cents)
        s.add(b)
    b.amount_cents, b.alerted = cents, ""
    await s.flush()
    return b


async def budget_status(s: AsyncSession, user: User, category: str) -> str:
    """记完一笔账后给模型的一句话：这一类和总预算用到多少了。"""
    spent = await month_spent(s, user)
    lines = []
    for b in await budgets(s, user):
        if b.category in (category, TOTAL):
            o = budget_out(b, spent)
            name = "总预算" if b.category == TOTAL else f"{b.category}预算"
            lines.append(f"{name} {o['amount']:g} 元，本月已花 {o['spent']:g}（{o['pct']}%）")
    return "；".join(lines)


async def budget_signals(s: AsyncSession, user: User) -> list[tuple[Budget, str, str]]:
    """主动检查用：本月第一次用到 80% / 100% 的预算。返回 [(预算, 档位键, 说明)]。"""
    month = _today(user).strftime("%Y-%m")
    spent = await month_spent(s, user)
    out = []
    for b in await budgets(s, user):
        o = budget_out(b, spent)
        level = "100" if o["pct"] >= 100 else ("80" if o["pct"] >= 80 else "")
        key = f"{month}:{level}"
        if level and b.alerted != key and not (level == "80" and b.alerted == f"{month}:100"):
            name = "总预算" if b.category == TOTAL else f"{b.category}预算"
            out.append((b, key, f"本月{name} {o['amount']:g} 元已经花了 {o['spent']:g}（{o['pct']}%）"))
    return out


# ---------- 固定支出 ----------

def _parse_day(text) -> date:
    try:
        return date.fromisoformat(str(text).strip()[:10])
    except ValueError:
        raise ValueError(f"日期写成 YYYY-MM-DD：{text}") from None


def advance(b: Bill) -> None:
    """顺延到下一期。"""
    d = _parse_day(b.next_due)
    if b.cycle == "weekly":
        nd = d + timedelta(days=7)
    elif b.cycle == "yearly":
        last = calendar.monthrange(d.year + 1, d.month)[1]
        nd = date(d.year + 1, d.month, min(b.anchor_day or d.day, last))
    else:
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        nd = date(y, m, min(b.anchor_day or d.day, calendar.monthrange(y, m)[1]))
    b.next_due = nd.isoformat()


def cycle_text(b: Bill) -> str:
    d = _parse_day(b.next_due)
    if b.cycle == "weekly":
        return f"每周{WEEKDAY_CN[d.weekday()]}"
    if b.cycle == "yearly":
        return f"每年 {d.month}月{b.anchor_day or d.day}日"
    return f"每月 {b.anchor_day or d.day} 号"


def bill_out(b: Bill, user: User) -> dict:
    d = _parse_day(b.next_due)
    if b.cycle == "weekly":
        monthly = b.amount_cents * 52 / 12
    elif b.cycle == "yearly":
        monthly = b.amount_cents / 12
    else:
        monthly = b.amount_cents
    return {
        "id": b.id, "name": b.name, "amount": _yuan(b.amount_cents), "category": b.category, "cycle": b.cycle,
        "cycle_text": cycle_text(b), "next_due": b.next_due, "next_due_text": day_text(d),
        "days_left": (d - _today(user)).days, "auto_renew": b.auto_renew, "remind_days_before": b.remind_days_before,
        "monthly_equiv": _yuan(round(monthly)), "note": b.note or "",
    }


async def bills(s: AsyncSession, user: User) -> list[Bill]:
    return list((await s.execute(select(Bill).where(Bill.user_id == user.id).order_by(Bill.next_due))).scalars().all())


async def find_bill(s: AsyncSession, user: User, name: str, *, fuzzy: bool = True) -> Bill | None:
    """fuzzy 只给「交过了」这类找一项用；新建和修改一律按名字精确找，免得「电费」改到「水电费」。"""
    name = (name or "").strip()
    rows = await bills(s, user)
    exact = next((b for b in rows if b.name == name), None)
    if exact or not fuzzy:
        return exact
    hits = [b for b in rows if name and (name in b.name or b.name in name)]
    return hits[0] if len(hits) == 1 else None


def _category(c: str | None) -> str:
    return c if c in records.CATEGORIES else "其他"


async def save_bill(s: AsyncSession, user: User, name: str, *, bill: Bill | None = None, amount=None,
                    cycle: str | None = None, next_due: str | None = None, category: str | None = None,
                    auto_renew: bool | None = None, remind_days_before: int | None = None,
                    note: str | None = None) -> tuple[Bill, bool]:
    """bill 给了就改它；否则按名字精确找到就改，找不到就新建。返回 (账单, 是否新建)。"""
    name = (name or "").strip()[:32]
    if not name:
        raise ValueError("要有名字，如「房租」「视频会员」")
    b = bill or await find_bill(s, user, name, fuzzy=False)
    created = b is None
    if created:
        if len(await bills(s, user)) >= MAX_BILLS:
            raise ValueError(f"固定支出最多记 {MAX_BILLS} 项")
        if amount is None or not next_due:
            raise ValueError("新记一项要有金额和下次扣款或交费的日期")
        b = Bill(user_id=user.id, name=name)
        s.add(b)
    if amount is not None:
        b.amount_cents = _cents(amount)
    if cycle:
        if cycle not in CYCLES:
            raise ValueError("cycle 只能是 monthly / yearly / weekly")
        b.cycle = cycle
    elif created:
        b.cycle = "monthly"
    if bill is not None:
        b.name = name
    if next_due:
        d = _parse_day(next_due)
        b.next_due, b.anchor_day, b.last_reminded = d.isoformat(), d.day, None
        # 填的是已经过去的日期（比如「每月 5 号」说成了上个月 5 号）：滚到今天以后，不补记账
        for _ in range(60):
            if _parse_day(b.next_due) >= _today(user):
                break
            advance(b)
    if category is not None or created:
        b.category = _category((category or "").strip())
    if auto_renew is not None:
        b.auto_renew = bool(auto_renew)
    if remind_days_before is not None:
        b.remind_days_before = max(0, min(30, int(remind_days_before)))
    if note is not None:
        b.note = note.strip()[:200]
    await s.flush()
    return b, created


async def mark_paid(s: AsyncSession, user: User, b: Bill, record_expense: bool = True, spent_at=None) -> None:
    if record_expense and b.amount_cents > 0:
        await records.add_expense(s, user, b.amount_cents / 100, _category(b.category), f"{b.name}（固定支出）",
                                  spent_at)
    advance(b)
    b.last_reminded = None
    await s.flush()


def monthly_total(rows: list[Bill], user: User) -> float:
    return round(sum(bill_out(b, user)["monthly_equiv"] for b in rows), 2)


async def overview(s: AsyncSession, user: User) -> dict:
    spent = await month_spent(s, user)
    rows = await bills(s, user)
    label, start, end = records.month_range(user, None)
    summary = await records.expense_summary(s, user, start, end, with_items=False)
    return {
        "month": label, "total_spent": _yuan(spent.get(TOTAL, 0)),
        "budgets": [budget_out(b, spent) for b in await budgets(s, user)],
        "bills": [bill_out(b, user) for b in rows], "bills_monthly_total": monthly_total(rows, user),
        "by_category": summary.get("by_category", []),
    }
