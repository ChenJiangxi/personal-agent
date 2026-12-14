"""资料页（底栏「资料」）、收藏、身边的人、邮箱。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Document, Expense, Goal, Habit, ListItem, Memory, Person, SavedItem, User
from ..services import mail, people, safety, saved
from ..timeutil import iso_local, local_to_utc, now_local
from .deps import current_user, get_session

router = APIRouter()


async def _count(s, model, *where) -> int:
    return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


@router.get("/library")
async def library(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    uid = user.id
    month_start = now_local(user.timezone).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    spent = (
        await s.execute(
            select(func.coalesce(func.sum(Expense.amount_cents), 0)).where(
                Expense.user_id == uid, Expense.spent_at >= local_to_utc(month_start.replace(tzinfo=None), user.timezone))
        )
    ).scalar_one()
    counts = {
        "saved": await _count(s, SavedItem, SavedItem.user_id == uid),
        "docs": await _count(s, Document, Document.user_id == uid),
        "people": await _count(s, Person, Person.user_id == uid),
        "goals": await _count(s, Goal, Goal.user_id == uid, Goal.status == "active"),
        "lists": await _count(s, ListItem, ListItem.user_id == uid, ListItem.done.is_(False)),
        "habits": await _count(s, Habit, Habit.user_id == uid, Habit.archived.is_(False)),
        "memories": await _count(s, Memory, Memory.user_id == uid, Memory.status == "active"),
        "expenses_month": round((spent or 0) / 100, 2),
    }
    upcoming = [
        {"person_id": p.id, "name": p.name, "label": o["label"], "next_text": o["next_text"],
         "days_left": o["days_left"], "lunar": o["lunar"]}
        for p, o in await people.upcoming(s, user, within_days=30, limit=3)
    ]
    recent = []
    for it in (await s.execute(select(SavedItem).where(SavedItem.user_id == uid).order_by(SavedItem.id.desc()).limit(5))).scalars():
        recent.append({"type": "saved", "id": it.id, "title": it.title or "（无标题）",
                       "subtitle": " · ".join(x for x in (saved.KINDS.get(it.kind, ""), it.source) if x),
                       "at": iso_local(it.created_at, user.timezone), "_t": it.created_at})
    for d in (await s.execute(select(Document).where(Document.user_id == uid).order_by(Document.updated_at.desc()).limit(5))).scalars():
        recent.append({"type": "doc", "id": d.id, "title": d.title, "subtitle": "文档",
                       "at": iso_local(d.updated_at, user.timezone), "_t": d.updated_at})
    for p in (await s.execute(select(Person).where(Person.user_id == uid).order_by(Person.updated_at.desc()).limit(5))).scalars():
        recent.append({"type": "person", "id": p.id, "title": p.name, "subtitle": p.relation or "身边的人",
                       "at": iso_local(p.updated_at, user.timezone), "_t": p.updated_at})
    recent.sort(key=lambda x: x["_t"], reverse=True)
    for r in recent:
        r.pop("_t")
    return {"counts": counts, "upcoming_dates": upcoming, "recent": recent[:5],
            "mail": mail.account_out(await mail.get_account(s, user), user.timezone)}


# ---------- 收藏 ----------

@router.get("/saved")
async def list_saved(q: str = "", kind: str = "", user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    return {"items": await saved.out_many(s, user, await saved.list_items(s, user, q, kind))}


async def _item(s, user, item_id):
    try:
        return await saved.get_own(s, user, item_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/saved/{item_id}")
async def get_saved(item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return (await saved.out_many(s, user, [await _item(s, user, item_id)], with_content=True))[0]


class SavedPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = None


@router.patch("/saved/{item_id}")
async def patch_saved(item_id: int, body: SavedPatch, user: User = Depends(current_user),
                      s: AsyncSession = Depends(get_session)):
    it = await _item(s, user, item_id)
    await safety.enforce_user_text(user, body.title, body.note, *(body.tags or []), scene=2)
    if body.title is not None and body.title.strip():
        it.title = body.title.strip()
    if body.note is not None:
        it.note = body.note.strip()
    if body.tags is not None:
        it.tags = [t.strip()[:8] for t in body.tags if t.strip()][:5]
    await s.commit()
    return (await saved.out_many(s, user, [it], with_content=True))[0]


@router.delete("/saved/{item_id}")
async def delete_saved(item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _item(s, user, item_id))
    await s.commit()
    return {"ok": True}


# ---------- 身边的人 ----------

class DateIn(BaseModel):
    label: str = Field(default="生日", max_length=12)
    date: str
    lunar: bool = False


class PersonIn(BaseModel):
    name: str | None = Field(default=None, max_length=32)
    relation: str | None = Field(default=None, max_length=16)
    aliases: list[str] | None = None
    dates: list[DateIn] | None = None
    notes: list[str] | None = None
    contacted: bool | None = None
    contact_every_days: int | None = Field(default=None, ge=0, le=365)
    phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=200)


async def _contact(p, body: "PersonIn", user) -> None:
    """电话和地址（地址要换坐标，是异步的，所以不放在 _apply 里）。"""
    if body.phone is not None:
        p.phone = people.clean_phone(body.phone)
    if body.address is not None and body.address.strip() != (p.address or ""):
        await people.set_address(p, body.address, user.city or "")


async def _person(s, user, person_id):
    try:
        return await people.get_own(s, user, person_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


def _apply(p: Person, body: PersonIn) -> None:
    from ..timeutil import utcnow

    if body.name is not None and body.name.strip():
        p.name = body.name.strip()
    if body.relation is not None:
        p.relation = body.relation.strip()
    if body.aliases is not None:
        p.aliases = [a.strip()[:32] for a in body.aliases if a.strip()][:8]
    if body.dates is not None:
        p.dates = people.clean_dates([d.model_dump() for d in body.dates])
    if body.notes is not None:
        p.notes = "\n".join(n.strip()[:100] for n in body.notes if n.strip())
    if body.contacted:
        p.last_contact_at = utcnow()
    if body.contact_every_days is not None:
        p.contact_every_days = body.contact_every_days
    p.updated_at = utcnow()


@router.get("/people")
async def list_people(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    outs = [people.person_out(p, user.timezone) for p in await people.all_people(s, user)]  # 已按最近更新排好
    outs.sort(key=lambda o: (o["next_date"] or {}).get("days_left") if o["next_date"] else 9999)
    return {"items": outs}


@router.post("/people")
async def create_person(body: PersonIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    if not (body.name or "").strip():
        raise HTTPException(400, "要有称呼")
    await safety.enforce_user_text(
        user, body.name, body.relation, body.address, *(body.aliases or []), *(body.notes or []), scene=2
    )
    if await people.find_by_name(s, user, body.name):
        raise HTTPException(400, f"已经记过{body.name.strip()}了")
    p = Person(user_id=user.id, name=body.name.strip(), aliases=[], dates=[], notes="")
    try:
        _apply(p, body)
        await _contact(p, body, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    s.add(p)
    await s.commit()
    return people.person_out(p, user.timezone)


@router.get("/people/{person_id}")
async def get_person(person_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return people.person_out(await _person(s, user, person_id), user.timezone)


@router.patch("/people/{person_id}")
async def patch_person(person_id: int, body: PersonIn, user: User = Depends(current_user),
                       s: AsyncSession = Depends(get_session)):
    p = await _person(s, user, person_id)
    await safety.enforce_user_text(
        user, body.name, body.relation, body.address, *(body.aliases or []), *(body.notes or []), scene=2
    )
    try:
        _apply(p, body)
        await _contact(p, body, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return people.person_out(p, user.timezone)


@router.delete("/people/{person_id}")
async def delete_person(person_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _person(s, user, person_id))
    await s.commit()
    return {"ok": True}


# ---------- 邮箱 ----------

@router.get("/mail")
async def get_mail(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"account": mail.account_out(await mail.get_account(s, user), user.timezone), "providers": mail.providers_out()}


class MailIn(BaseModel):
    address: str = Field(max_length=200)
    secret: str = Field(max_length=200)
    provider: str = ""
    imap_host: str = Field(default="", max_length=100)
    imap_port: int = Field(default=0, ge=0, le=65535)
    smtp_host: str = Field(default="", max_length=100)
    smtp_port: int = Field(default=0, ge=0, le=65535)
    can_send: bool = False


@router.post("/mail")
async def connect_mail(body: MailIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    try:
        acc = await mail.connect(s, user, body.address, body.secret, imap_host=body.imap_host, imap_port=body.imap_port,
                                 smtp_host=body.smtp_host, smtp_port=body.smtp_port, provider_id=body.provider)
    except mail.MailError as e:
        await s.rollback()
        raise HTTPException(400, str(e)) from None
    acc.can_send = body.can_send
    await s.commit()
    return {"account": mail.account_out(acc, user.timezone)}


class MailPatch(BaseModel):
    can_send: bool | None = None
    digest: bool | None = None
    digest_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


@router.patch("/mail")
async def patch_mail(body: MailPatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    acc = await mail.get_account(s, user)
    if acc is None:
        raise HTTPException(404, "还没连邮箱")
    if body.digest is not None:
        acc.digest = body.digest
    if body.can_send is not None:
        acc.can_send = body.can_send
    if body.digest_time:
        acc.digest_time = body.digest_time
    await s.commit()
    return {"account": mail.account_out(acc, user.timezone)}


@router.delete("/mail")
async def disconnect_mail(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    acc = await mail.get_account(s, user)
    if acc is not None:
        await s.delete(acc)
        await s.commit()
    return {"ok": True}
