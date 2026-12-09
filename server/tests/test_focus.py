"""专注：开始时设一条到点提醒；提前结束取消那条提醒；到点之后才结束算做完；
到点 30 分钟还没收尾的按计划分钟数记成做完。"""

from datetime import timedelta

import pytest

from app.models import ListItem, Reminder
from app.services import focus

from .helpers import reload


async def test_start_creates_end_reminder(session, clock, user):
    f = await focus.start(session, user, minutes=25, title="写周报")
    await session.commit()

    assert (f.status, f.ends_at) == ("running", clock.now + timedelta(minutes=25))
    r = await session.get(Reminder, f.reminder_id)
    assert (r.status, r.next_fire_at, r.system_key, r.require_confirm) == ("active", f.ends_at, "focus", False)
    assert "写周报" in r.title


@pytest.mark.parametrize("cancelled, status", [(False, "done"), (True, "cancelled")])
async def test_finishing_early_cancels_end_reminder(session, clock, user, cancelled, status):
    f = await focus.start(session, user, minutes=25, title="写周报")
    clock.advance(minutes=10)

    await focus.finish(session, user, f, cancelled=cancelled)
    await session.commit()

    assert (f.status, f.actual_min) == (status, 10)
    r = await session.get(Reminder, f.reminder_id)
    assert (r.status, r.next_fire_at) == ("cancelled", None)


async def test_giving_up_after_end_counts_as_done(session, clock, user):
    f = await focus.start(session, user, minutes=25, title="写周报")
    clock.advance(minutes=27)

    await focus.finish(session, user, f, cancelled=True)  # 时间已经实打实专注过了

    assert (f.status, f.actual_min) == ("done", 25)


async def test_finish_can_tick_off_the_item(session, clock, user):
    item = ListItem(user_id=user.id, list_name="待办", content="写周报")
    session.add(item)
    await session.flush()
    f = await focus.start(session, user, minutes=25, item_id=item.id)
    clock.advance(minutes=25)

    ticked = await focus.finish(session, user, f, done_item=True)

    assert ticked is item and item.done and item.done_at == clock.now
    assert f.title == "写周报"


async def test_sweep_marks_stale_running_sessions_done(session, clock, user):
    f = await focus.start(session, user, minutes=25, title="写周报")
    await session.commit()

    clock.advance(minutes=25 + 20)
    assert (await focus.current(session, user)).id == f.id  # 到点 30 分钟内还算进行中，等用户回来回答

    clock.advance(minutes=15)
    assert await focus.current(session, user) is None  # current() 先扫一遍
    f = await reload(session, f)
    assert (f.status, f.actual_min, f.ended_at) == ("done", 25, f.ends_at)
    assert await focus.minutes_between(session, user, f.started_at, clock.now) == (25, 1)
