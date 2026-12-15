"""专属页面、钱（预算和固定支出）、家庭、订阅日历。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Bill, User
from ..services import calfeed, family, money, safety, spaces
from .deps import current_user, get_session

router = APIRouter()


# ---------- 专属页面 ----------

async def _space(s, user, space_id):
    try:
        return await spaces.get_own(s, user, space_id)
    except spaces.SpaceError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/spaces")
async def list_spaces(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"items": [await spaces.space_out(s, user, sp) for sp in await spaces.list_spaces(s, user)]}


@router.get("/spaces/{space_id}")
async def get_space(space_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await spaces.space_out(s, user, await _space(s, user, space_id), with_blocks=True)


class SpacePatch(BaseModel):
    title: str | None = Field(default=None, max_length=40)
    icon: str | None = None
    description: str | None = Field(default=None, max_length=200)
    pinned: bool | None = None


@router.patch("/spaces/{space_id}")
async def patch_space(space_id: int, body: SpacePatch, user: User = Depends(current_user),
                      s: AsyncSession = Depends(get_session)):
    sp = await _space(s, user, space_id)
    await safety.enforce_user_text(user, body.title, body.description, scene=2)
    if body.title and body.title.strip():
        sp.title = body.title.strip()
    if body.icon in spaces.ICONS:
        sp.icon = body.icon
    if body.description is not None:
        sp.description = body.description.strip()
    if body.pinned is not None:
        sp.pinned = body.pinned
    await s.commit()
    return await spaces.space_out(s, user, sp, with_blocks=True)


@router.delete("/spaces/{space_id}")
async def delete_space(space_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _space(s, user, space_id))
    await s.commit()
    return {"ok": True}


class CheckIn(BaseModel):
    block_id: str
    item_id: str
    done: bool = True


@router.post("/spaces/{space_id}/check")
async def check_item(space_id: int, body: CheckIn, user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    sp = await _space(s, user, space_id)
    try:
        spaces.update(sp, {"check": [{"block_id": body.block_id, "item": body.item_id, "done": body.done}]})
    except spaces.SpaceError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return await spaces.space_out(s, user, sp, with_blocks=True)


class BlockText(BaseModel):
    text: str = Field(max_length=2000)


@router.patch("/spaces/{space_id}/blocks/{block_id}")
async def patch_block(space_id: int, block_id: str, body: BlockText, user: User = Depends(current_user),
                      s: AsyncSession = Depends(get_session)):
    sp = await _space(s, user, space_id)
    block = next((b for b in sp.blocks or [] if b.get("id") == block_id), None)
    if block is None or block.get("type") != "notes":
        raise HTTPException(400, "只有备注块能直接改")
    await safety.enforce_user_text(user, body.text, scene=2)
    try:
        spaces.update(sp, {"update_blocks": [{"id": block_id, "text": body.text}]})
    except spaces.SpaceError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return await spaces.space_out(s, user, sp, with_blocks=True)


# ---------- 钱 ----------

@router.get("/money")
async def get_money(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await money.overview(s, user)


class BudgetIn(BaseModel):
    category: str = Field(default=money.TOTAL, max_length=16)
    amount: float = Field(ge=0)


@router.put("/budgets")
async def put_budget(body: BudgetIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    try:
        await money.set_budget(s, user, body.category, body.amount)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    spent = await money.month_spent(s, user)
    return {"budgets": [money.budget_out(b, spent) for b in await money.budgets(s, user)]}


class BillIn(BaseModel):
    name: str | None = Field(default=None, max_length=32)
    amount: float | None = Field(default=None, ge=0)
    cycle: str | None = None
    next_due: str | None = None
    category: str | None = Field(default=None, max_length=16)
    auto_renew: bool | None = None
    remind_days_before: int | None = Field(default=None, ge=0, le=30)
    note: str | None = Field(default=None, max_length=200)


async def _bill(s, user, bill_id) -> Bill:
    b = await s.get(Bill, bill_id)
    if b is None or b.user_id != user.id:
        raise HTTPException(404, "找不到这项固定支出")
    return b


@router.post("/bills")
async def create_bill(body: BillIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.name, body.category, body.note, scene=2)
    if (body.name or "").strip() in [b.name for b in await money.bills(s, user)]:
        raise HTTPException(400, "已经有同名的一项了")
    try:
        b, _ = await money.save_bill(s, user, body.name or "", amount=body.amount, cycle=body.cycle,
                                     next_due=body.next_due, category=body.category, auto_renew=body.auto_renew,
                                     remind_days_before=body.remind_days_before, note=body.note)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return money.bill_out(b, user)


@router.patch("/bills/{bill_id}")
async def patch_bill(bill_id: int, body: BillIn, user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    b = await _bill(s, user, bill_id)
    await safety.enforce_user_text(user, body.name, body.category, body.note, scene=2)
    new_name = (body.name or "").strip() or b.name
    if new_name != b.name and new_name in [x.name for x in await money.bills(s, user)]:
        raise HTTPException(400, "已经有同名的一项了")
    try:
        await money.save_bill(s, user, new_name, bill=b, amount=body.amount, cycle=body.cycle,
                              next_due=body.next_due, category=body.category, auto_renew=body.auto_renew,
                              remind_days_before=body.remind_days_before, note=body.note)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return money.bill_out(b, user)


@router.delete("/bills/{bill_id}")
async def delete_bill(bill_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _bill(s, user, bill_id))
    await s.commit()
    return {"ok": True}


class PaidIn(BaseModel):
    record_expense: bool = True


@router.post("/bills/{bill_id}/paid")
async def bill_paid(bill_id: int, body: PaidIn | None = None, user: User = Depends(current_user),
                    s: AsyncSession = Depends(get_session)):
    b = await _bill(s, user, bill_id)
    try:
        await money.mark_paid(s, user, b, body.record_expense if body else True)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return money.bill_out(b, user)


# ---------- 家庭 ----------

async def _family_resp(s, user) -> dict:
    f = await family.family_of(s, user)
    return {"family": await family.family_out(s, user, f) if f else None}


def _fail(e: family.FamilyError):
    return HTTPException(400, str(e))


@router.get("/family")
async def get_family(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await _family_resp(s, user)


class FamilyIn(BaseModel):
    name: str = Field(default="我们家", max_length=20)


@router.post("/family")
async def create_family(body: FamilyIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.name, scene=1)
    try:
        await family.create(s, user, body.name)
    except family.FamilyError as e:
        raise _fail(e) from None
    await s.commit()
    return await _family_resp(s, user)


class JoinIn(BaseModel):
    token: str = Field(max_length=40)
    label: str = Field(default="", max_length=16)


@router.post("/family/join")
async def join_family(body: JoinIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.label, scene=1)
    try:
        await family.join(s, user, body.token, body.label)
    except family.FamilyError as e:
        raise _fail(e) from None
    await s.commit()
    return await _family_resp(s, user)


class LabelIn(BaseModel):
    label: str = Field(min_length=1, max_length=16)


@router.patch("/family/me")
async def set_label(body: LabelIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.label, scene=1)
    m = await family.membership(s, user)
    if m is None:
        raise HTTPException(404, "你还没有家庭")
    m.label = body.label.strip()
    await s.commit()
    return await _family_resp(s, user)


@router.delete("/family/me")
async def leave_family(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await family.leave(s, user)
    await s.commit()
    return {"ok": True}


class ListName(BaseModel):
    name: str = Field(min_length=1, max_length=32)


@router.post("/family/lists")
async def share(body: ListName, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.name, scene=2)
    try:
        await family.share_list(s, user, body.name)
    except family.FamilyError as e:
        raise _fail(e) from None
    await s.commit()
    return await _family_resp(s, user)


@router.delete("/family/lists/{name}")
async def unshare(name: str, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await family.unshare_list(s, user, name)
    await s.commit()
    return await _family_resp(s, user)


@router.post("/family/invite")
async def invite(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    try:
        f = await family.new_invite(s, user)
    except family.FamilyError as e:
        raise _fail(e) from None
    await s.commit()
    return {"token": f.invite_token, **await _family_resp(s, user)}


# ---------- 订阅日历 & 应用内月历 ----------

@router.get("/calendar")
async def get_calendar(user: User = Depends(current_user)):
    return calfeed.urls(user)


@router.get("/calendar/month")
async def get_calendar_month(
    year: int | None = None,
    month: int | None = None,
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session),
):
    try:
        return await calfeed.month_view(s, user, year=year, month=month)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@router.post("/calendar")
async def enable_calendar(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    calfeed.new_token(user)  # 开启或换新链接，旧链接立刻失效
    await s.commit()
    return calfeed.urls(user)


@router.delete("/calendar")
async def disable_calendar(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    user.calendar_token = None
    await s.commit()
    return {"ok": True}
