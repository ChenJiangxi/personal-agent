"""用户身边的人：称呼、关系、生日和纪念日（支持农历）、喜好近况、多久没联系。"""

import re
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Person, User
from ..timeutil import WEEKDAY_CN, iso_local, now_local, utcnow

MAX_PEOPLE = 300
RELATIONS = ("家人", "朋友", "同事", "客户", "其他")
_LUNAR_MONTH = "正二三四五六七八九十冬腊"
_DAY_TENS = ("初", "十", "廿", "三")


def lunar_text(month: int, day: int) -> str:
    if day == 10:
        d = "初十"
    elif day == 20:
        d = "二十"
    elif day == 30:
        d = "三十"
    else:
        d = _DAY_TENS[day // 10] + "一二三四五六七八九"[day % 10 - 1]
    return f"农历{_LUNAR_MONTH[month - 1]}月{d}"


def parse_date(text: str) -> tuple[int | None, int, int]:
    """'MM-DD' 或 'YYYY-MM-DD' → (年或 None, 月, 日)；不合法抛 ValueError。"""
    m = re.fullmatch(r"(?:(\d{4})-)?(\d{1,2})-(\d{1,2})", str(text or "").strip())
    if not m:
        raise ValueError(f"日期写成 MM-DD 或 YYYY-MM-DD：{text}")
    y, mo, d = (int(m.group(1)) if m.group(1) else None), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        raise ValueError(f"日期不对：{text}")
    return y, mo, d


def clean_dates(items) -> list[dict]:
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        label = str(it.get("label") or "生日").strip()[:12] or "生日"
        y, mo, d = parse_date(it.get("date"))
        lunar = bool(it.get("lunar"))
        if lunar and d > 30:
            raise ValueError("农历没有 31 号")
        out.append({"label": label, "date": (f"{y:04d}-" if y else "") + f"{mo:02d}-{d:02d}", "lunar": lunar})
    return out[:10]


def _solar_of_lunar(year: int, month: int, day: int) -> date | None:
    from lunar_python import Lunar

    for dd in (day, 29):  # 农历小月没有三十，退到廿九
        try:
            s = Lunar.fromYmd(year, month, dd).getSolar()
            return date(s.getYear(), s.getMonth(), s.getDay())
        except Exception:  # noqa: BLE001
            continue
    return None


def next_occurrence(item: dict, today: date) -> tuple[date, int | None] | None:
    """下一次（含今天）的公历日期，和知道年份时那天是第几年。"""
    y, mo, d = parse_date(item["date"])
    if item.get("lunar"):
        best = None
        for ly in (today.year - 1, today.year, today.year + 1):
            sd = _solar_of_lunar(ly, mo, d)
            if sd and sd >= today and (best is None or sd < best[0]):
                best = (sd, ly)
        if best is None:
            return None
        return best[0], (best[1] - y) if y else None
    for yy in (today.year, today.year + 1):
        try:
            sd = date(yy, mo, d)
        except ValueError:  # 2 月 29 日
            sd = date(yy, mo, 28)
        if sd >= today:
            return sd, (yy - y) if y else None
    return None


def date_out(item: dict, today: date) -> dict:
    y, mo, d = parse_date(item["date"])
    text = lunar_text(mo, d) if item.get("lunar") else f"{mo}月{d}日"
    nxt = next_occurrence(item, today)
    out = {"label": item.get("label") or "生日", "date": item["date"], "lunar": bool(item.get("lunar")),
           "date_text": (f"{y}年" if y and not item.get("lunar") else "") + text,
           "next": None, "next_text": "", "days_left": None, "age": None}
    if nxt:
        sd, age = nxt
        out.update(next=sd.isoformat(), next_text=f"{sd.month}月{sd.day}日（周{WEEKDAY_CN[sd.weekday()]}）",
                   days_left=(sd - today).days, age=age if age and age > 0 else None)
    return out


def _notes(p: Person) -> list[str]:
    return [ln.strip() for ln in (p.notes or "").splitlines() if ln.strip()]


def person_out(p: Person, tz: str) -> dict:
    today = now_local(tz).date()
    dates = sorted((date_out(d, today) for d in (p.dates or [])),
                   key=lambda x: x["days_left"] if x["days_left"] is not None else 9999)
    since = p.last_contact_at or p.created_at
    due = bool(p.contact_every_days and since and utcnow() - since > timedelta(days=p.contact_every_days))
    return {
        "id": p.id, "name": p.name, "relation": p.relation or "", "aliases": p.aliases or [], "dates": dates,
        "next_date": dates[0] if dates and dates[0]["days_left"] is not None else None, "notes": _notes(p),
        "last_contact_at": iso_local(p.last_contact_at, tz), "contact_every_days": p.contact_every_days,
        "contact_due": due, "created_at": iso_local(p.created_at, tz), "updated_at": iso_local(p.updated_at, tz),
        "phone": p.phone or "", "address": p.address or "", "lat": p.lat, "lon": p.lon,
    }


async def all_people(s: AsyncSession, user: User) -> list[Person]:
    return list(
        (await s.execute(select(Person).where(Person.user_id == user.id).order_by(Person.updated_at.desc()))).scalars().all()
    )


def _names(p: Person) -> list[str]:
    return [n for n in [p.name, *(p.aliases or [])] if n]


async def find_by_name(s: AsyncSession, user: User, name: str) -> Person | None:
    name = (name or "").strip()
    if not name:
        return None
    for p in await all_people(s, user):
        if any(n.lower() == name.lower() for n in _names(p)):
            return p
    return None


async def get_own(s: AsyncSession, user: User, person_id) -> Person:
    try:
        p = await s.get(Person, int(str(person_id).lstrip("pP")))
    except (TypeError, ValueError):
        p = None
    if p is None or p.user_id != user.id:
        raise LookupError("找不到这个人")
    return p


async def mentioned(s: AsyncSession, user: User, text: str, limit: int = 3) -> list[Person]:
    """这句话里提到的人（按称呼和别名匹配，单字称呼不算，免得误伤）。"""
    if not text:
        return []
    hits = [p for p in await all_people(s, user) if any(len(n) >= 2 and n in text for n in _names(p))]
    return hits[:limit]


async def upsert(s: AsyncSession, user: User, name: str, *, relation: str | None = None,
                 aliases: list[str] | None = None, dates: list[dict] | None = None,
                 add_notes: list[str] | None = None, remove_notes: list[str] | None = None,
                 contacted: bool = False, contact_every_days: int | None = None, phone: str | None = None,
                 address: str | None = None) -> tuple[Person, bool, list[str]]:
    """按称呼或别名找到就更新，找不到就新建。返回 (人, 是否新建, 改了什么)。"""
    name = (name or "").strip()[:32]
    if not name:
        raise ValueError("要有称呼")
    p = await find_by_name(s, user, name)
    created = p is None
    changes: list[str] = []
    if created:
        n = (await s.execute(select(func.count()).select_from(Person).where(Person.user_id == user.id))).scalar_one()
        if n >= MAX_PEOPLE:
            raise ValueError(f"最多记 {MAX_PEOPLE} 个人")
        p = Person(user_id=user.id, name=name, aliases=[], dates=[], notes="")
        s.add(p)
    if relation:
        p.relation = relation.strip()[:16]
    if aliases:
        merged = list(dict.fromkeys([*(p.aliases or []), *[a.strip()[:32] for a in aliases if a and a.strip()]]))
        p.aliases = [a for a in merged if a != p.name][:8]
    if dates:
        new = clean_dates(dates)
        kept = [d for d in (p.dates or []) if d.get("label") not in {x["label"] for x in new}]
        p.dates = kept + new
        today = now_local(user.timezone).date()
        changes += [f"记下{d['label']}：{date_out(d, today)['date_text']}" for d in new]
    notes = _notes(p)
    for rm in remove_notes or []:
        rm = (rm or "").strip()
        if not rm:
            continue
        before = len(notes)
        notes = [n for n in notes if rm not in n]
        if len(notes) < before:
            changes.append(f"删掉备注「{rm}」")
    for add in add_notes or []:
        add = (add or "").strip()[:100]
        if add and add not in notes:
            notes.append(add)
            changes.append(add)
    p.notes = "\n".join(notes[-40:])
    if contacted:
        p.last_contact_at = utcnow()
        changes.append("今天联系过")
    if contact_every_days is not None:
        p.contact_every_days = max(0, min(365, int(contact_every_days)))
    if phone is not None:
        p.phone = clean_phone(phone)
        if p.phone:
            changes.append(f"记下电话：{p.phone}")
    if address is not None:
        changes += await set_address(p, address, user.city or "")
    p.updated_at = utcnow()
    await s.flush()
    return p, created, changes


def clean_phone(v: str) -> str:
    import re

    v = re.sub(r"[\s\-()（）]", "", str(v or ""))[:32]
    if v and not re.fullmatch(r"\+?\d{3,20}", v):
        raise ValueError("电话号码只能有数字（可以带 +）")
    return v


async def set_address(p: Person, address: str, city: str = "") -> list[str]:
    from ..agent import info

    p.address = str(address or "").strip()[:200]
    p.lat = p.lon = None
    if not p.address:
        return []
    loc = await info.geocode_address(p.address, city)
    if loc:
        p.lat, p.lon = loc
    return [f"记下地址：{p.address}"]


def _occurrences(p: Person, today: date):
    for d in p.dates or []:
        try:
            o = date_out(d, today)
        except ValueError:
            continue
        if o["days_left"] is not None:
            yield o


async def upcoming(s: AsyncSession, user: User, within_days: int = 30, limit: int = 5) -> list[tuple[Person, dict]]:
    today = now_local(user.timezone).date()
    out = [(p, o) for p in await all_people(s, user) for o in _occurrences(p, today) if o["days_left"] <= within_days]
    out.sort(key=lambda x: x[1]["days_left"])
    return out[:limit]


def render_person(p: Person, tz: str) -> str:
    o = person_out(p, tz)
    line = f"- [p{p.id}] {p.name}" + (f"（{p.relation}）" if p.relation else "")
    if o["next_date"]:
        n = o["next_date"]
        line += f"；{n['label']} {n['date_text']}，下次 {n['next_text']}，还有 {n['days_left']} 天"
    if o["notes"]:
        line += "；" + "；".join(o["notes"][:8])
    if p.last_contact_at:
        line += f"；上次联系 {(utcnow() - p.last_contact_at).days} 天前"
    return line


async def signals(s: AsyncSession, user: User) -> list[tuple[int, str, str]]:
    """主动检查用：7 天内、明天、今天的日子，太久没联系的人。
    返回 [(person_id, 提醒键, 说明)]，最急的在前；每个日子的每个阶段（一周内 / 明天 / 当天）各提一次。"""
    today = now_local(user.timezone).date()
    out = []
    for p in await all_people(s, user):
        seen = p.reminded or {}
        for o in _occurrences(p, today):
            dl = o["days_left"]
            stage = "today" if dl == 0 else "tomorrow" if dl == 1 else ("week" if dl <= 7 else None)
            key = f"{o['label']}:{o['next']}:{stage}"
            if stage and key not in seen:
                when = "就是今天" if o["days_left"] == 0 else f"还有 {o['days_left']} 天（{o['next_text']}）"
                lunar = f"，{o['date_text']}" if o["lunar"] else ""
                age = f"，{o['age']} 岁" if o["age"] and o["label"] == "生日" else ""
                hint = "；可以问要不要帮着想礼物或写祝福" if stage == "week" else ""
                out.append((p.id, key, f"{p.name}的{o['label']}{when}{lunar}{age}{hint}", dl))
        if p.contact_every_days:
            since = p.last_contact_at or p.created_at
            last_nudge = seen.get("contact_nudged_on")
            if since and (utcnow() - since).days > p.contact_every_days and (
                not last_nudge or (today - date.fromisoformat(last_nudge)).days >= p.contact_every_days
            ):
                out.append((p.id, "contact", f"已经 {(utcnow() - since).days} 天没和{p.name}联系了", 99))
    out.sort(key=lambda x: x[3])
    return [(pid, key, text) for pid, key, text, _ in out]


async def mark_reminded(s: AsyncSession, user: User, items: list[tuple[int, str, str]]) -> None:
    today = now_local(user.timezone).date().isoformat()
    for pid, key, _ in items:
        p = await s.get(Person, pid)
        if p is None or p.user_id != user.id:
            continue
        seen = dict(p.reminded or {})
        if key == "contact":
            seen["contact_nudged_on"] = today
        else:
            seen[key] = True
        # 只留最近 30 个键，免得越攒越多
        p.reminded = dict(list(seen.items())[-30:])
