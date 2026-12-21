"""家庭：建家庭、发邀请、加入退出、把清单共享给家人。每人最多属于一个家庭。"""

import secrets

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Family, FamilyMember, ListItem, SharedList, User


class FamilyError(Exception):
    pass


async def membership(s: AsyncSession, user: User) -> FamilyMember | None:
    return (await s.execute(select(FamilyMember).where(FamilyMember.user_id == user.id))).scalar_one_or_none()


async def family_of(s: AsyncSession, user: User) -> Family | None:
    m = await membership(s, user)
    return await s.get(Family, m.family_id) if m else None


async def shared_lists(s: AsyncSession, family_id: int | None) -> list[SharedList]:
    if not family_id:
        return []
    return list((await s.execute(select(SharedList).where(SharedList.family_id == family_id).order_by(SharedList.id))).scalars().all())


async def shared_ids(s: AsyncSession, user: User) -> dict[int, str]:
    """我能看到的共享清单 {id: 名字}。"""
    m = await membership(s, user)
    return {sl.id: sl.name for sl in await shared_lists(s, m.family_id if m else None)}


async def labels(s: AsyncSession, family_id: int) -> dict[int, str]:
    rows = (await s.execute(select(FamilyMember).where(FamilyMember.family_id == family_id).order_by(FamilyMember.id))).scalars().all()
    return {m.user_id: m.label for m in rows}


async def family_out(s: AsyncSession, user: User, f: Family) -> dict:
    members = (await s.execute(select(FamilyMember).where(FamilyMember.family_id == f.id).order_by(FamilyMember.id))).scalars().all()
    return {
        "id": f.id, "name": f.name,
        "members": [{"user_id": m.user_id, "label": m.label or ("我" if m.user_id == user.id else "家人"),
                     "is_me": m.user_id == user.id, "role": "owner" if m.user_id == f.owner_id else "member"}
                    for m in members],
        "lists": [sl.name for sl in await shared_lists(s, f.id)],
        "invite_token": f.invite_token if f.owner_id == user.id else None,
    }


async def create(s: AsyncSession, user: User, name: str = "") -> Family:
    if await membership(s, user):
        raise FamilyError("你已经在一个家庭里了")
    f = Family(name=(name or "我们家").strip()[:20] or "我们家", owner_id=user.id, invite_token=secrets.token_urlsafe(16)[:22])
    s.add(f)
    await s.flush()
    s.add(FamilyMember(family_id=f.id, user_id=user.id, label=""))  # 「我」只在自己看的时候显示
    await s.flush()
    return f


async def join(s: AsyncSession, user: User, token: str, label: str = "") -> Family:
    f = (await s.execute(select(Family).where(Family.invite_token == (token or "").strip()))).scalar_one_or_none()
    if f is None:
        raise FamilyError("邀请已经失效了，让家人重新发一次")
    m = await membership(s, user)
    if m is not None:
        if m.family_id == f.id:
            return f
        raise FamilyError("你已经在另一个家庭里了，先退出再加入")
    count = len(await labels(s, f.id))
    if count >= 8:
        raise FamilyError("这个家庭已经满 8 个人了")
    s.add(FamilyMember(family_id=f.id, user_id=user.id, label=(label or "").strip()[:16] or "家人"))
    await s.flush()
    return f


async def leave(s: AsyncSession, user: User) -> None:
    m = await membership(s, user)
    if m is None:
        return
    f = await s.get(Family, m.family_id)
    lists = await shared_lists(s, m.family_id)
    if f is not None and f.owner_id == user.id:
        # 建家庭的人退出就解散：共享清单里的东西各自变回加的人自己的
        if lists:
            await s.execute(update(ListItem).where(ListItem.shared_list_id.in_([sl.id for sl in lists]))
                            .values(shared_list_id=None))
        await s.delete(f)
    else:
        # 自己加进共享清单的东西留在家里，不带走
        await s.delete(m)
    await s.flush()


async def share_list(s: AsyncSession, user: User, name: str) -> SharedList:
    m = await membership(s, user)
    if m is None:
        raise FamilyError("还没有家庭。先在小程序「功能 → 家庭」里建一个、把家人拉进来")
    name = (name or "").strip()[:32]
    if not name:
        raise FamilyError("要说是哪个清单")
    sl = next((x for x in await shared_lists(s, m.family_id) if x.name == name), None)
    if sl is None:
        sl = SharedList(family_id=m.family_id, name=name, created_by=user.id)
        s.add(sl)
        await s.flush()
    # 我这个清单里已有的项一起带过去
    await s.execute(update(ListItem).where(ListItem.user_id == user.id, ListItem.list_name == name,
                                           ListItem.shared_list_id.is_(None)).values(shared_list_id=sl.id))
    await s.flush()
    return sl


async def unshare_list(s: AsyncSession, user: User, name: str) -> None:
    m = await membership(s, user)
    if m is None:
        return
    sl = next((x for x in await shared_lists(s, m.family_id) if x.name == name), None)
    if sl is None:
        return
    await s.execute(update(ListItem).where(ListItem.shared_list_id == sl.id).values(shared_list_id=None))
    await s.delete(sl)
    await s.flush()


async def new_invite(s: AsyncSession, user: User) -> Family:
    f = await family_of(s, user)
    if f is None or f.owner_id != user.id:
        raise FamilyError("只有建家庭的人能发邀请")
    f.invite_token = secrets.token_urlsafe(16)[:22]
    await s.flush()
    return f


async def prompt_note(s: AsyncSession, user: User) -> str:
    f = await family_of(s, user)
    if f is None:
        return ""
    others = [lb or "家人" for uid, lb in (await labels(s, f.id)).items() if uid != user.id]
    lists = [sl.name for sl in await shared_lists(s, f.id)]
    return (f"家庭「{f.name}」，成员：{'、'.join(others) or '还没有别人'}；"
            f"和家人共享的清单：{'、'.join(lists) or '还没有'}（往这些清单里加东西，家人都看得到）")
