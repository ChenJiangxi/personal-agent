"""买会员卡到账（mark_paid）：同一笔只加一次天数；没过期的会员接着往后叠。"""

import asyncio
from datetime import timedelta

from app import db
from app.models import PayOrder
from app.services import membership

from .helpers import reload


async def paid_order(s, user, *, days: int = 31, status: str = "created", no: str = "pa1xtest") -> PayOrder:
    o = PayOrder(user_id=user.id, out_trade_no=no, product_id="vip_month", days=days, price=1500, status=status)
    s.add(o)
    await s.commit()
    return o


async def test_mark_paid_twice_adds_days_once(session, clock, user):
    order = await paid_order(session, user)

    assert await membership.mark_paid(session, order, "wx-1") is True
    assert await membership.mark_paid(session, order, "wx-1") is False  # 发货通知重推、查单补单

    user = await reload(session, user)
    assert user.member_until == clock.now + timedelta(days=31)
    order = await reload(session, order)
    assert (order.status, order.wx_order_id) == ("paid", "wx-1")


async def test_notify_and_reconcile_racing_add_days_once(session, clock, user):
    # 发货通知和定时查单同时到：各用各的会话，也只加一次
    order = await paid_order(session, user)

    async def pay():
        async with db.session() as s:
            o = await s.get(PayOrder, order.id)
            return await membership.mark_paid(s, o)

    results = await asyncio.gather(pay(), pay())
    assert sorted(results) == [False, True]
    user = await reload(session, user)
    assert user.member_until == clock.now + timedelta(days=31)


async def test_days_stack_on_unexpired_membership(session, clock, user):
    user.member_until = clock.now + timedelta(days=10)
    await session.commit()
    order = await paid_order(session, user)

    await membership.mark_paid(session, order)

    user = await reload(session, user)
    assert user.member_until == clock.now + timedelta(days=41)


async def test_days_start_from_now_when_expired(session, clock, user):
    user.member_until = clock.now - timedelta(days=3)
    await session.commit()
    order = await paid_order(session, user, status="closed")  # 本地超时关掉的单，后来到账也照样加

    assert await membership.mark_paid(session, order) is True

    user = await reload(session, user)
    assert user.member_until == clock.now + timedelta(days=31)
