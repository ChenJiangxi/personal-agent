"""「今天要做」：按清单分组、组的先后按用户加进去的先后；一周内过期没做的带到今天；今天做完的留着打勾。"""

from datetime import timedelta

import pytest

from app.models import ListItem
from app.services import records

TODAY = "2026-12-10"  # 周四


@pytest.fixture
async def items(session, clock, user):
    clock.set_local(f"{TODAY} 12:00")

    async def add(list_name, content, due, done_at=None):
        session.add(ListItem(user_id=user.id, list_name=list_name, content=content, due=due,
                             done=done_at is not None, done_at=done_at))
        await session.flush()  # 一条一条加，created_at 有先后

    # 先加的是「生活」，所以它排在「工作」前面（不是按名字排）
    await add("生活", "买菜", TODAY)
    await add("工作", "写周报", TODAY)
    await add("生活", "交水费", "2026-12-07")                    # 过期 3 天没做：带到今天
    await add("工作", "回邮件", TODAY)
    await add("工作", "交报告", TODAY, done_at=clock.now)        # 今天做完：留着打勾
    await add("工作", "约体检", "2026-12-03")                    # 正好一周前：还带
    await add("生活", "修自行车", "2026-12-02")                  # 八天前：太久，留在清单页
    await add("工作", "订机票", "2026-12-08", done_at=clock.now - timedelta(days=1))  # 过期但做完了
    await add("工作", "开会", "2026-12-11")                      # 明天
    await add("工作", "随手记", None)                            # 不定哪天
    await session.commit()


def contents(group):
    return [i["content"] for i in group["items"]]


async def test_todo_day_groups_in_user_order_with_carry_over(session, user, items):
    groups = await records.todo_day(session, user)

    assert [g["name"] for g in groups] == ["生活", "工作"]
    life, work = groups
    assert contents(life) == ["买菜", "交水费"]
    assert contents(work) == ["写周报", "回邮件", "交报告", "约体检"]

    late = life["items"][1]
    assert (late["done"], late["due_text"]) == (False, "已过 3 天")
    done = work["items"][2]
    assert done["done"] is True and done["done_at"] is not None


async def test_todo_day_without_carry_over_only_that_day(session, user, items):
    groups = await records.todo_day(session, user, "2026-12-07", carry_over=False)
    assert [(g["name"], contents(g)) for g in groups] == [("生活", ["交水费"])]


async def test_week_counts_put_overdue_on_today(session, user, items):
    counts = await records.week_counts(session, user)

    assert [c["day"] for c in counts] == [f"2026-12-{d}" for d in range(10, 17)]
    # 今天：买菜、写周报、回邮件 + 过期没做的交水费、约体检；做完的交报告不算，八天前的修自行车不算
    assert counts[0]["count"] == 5
    assert counts[1]["count"] == 1  # 明天的开会
    assert sum(c["count"] for c in counts[2:]) == 0
