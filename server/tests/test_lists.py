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


async def test_time_list_name_normalized_and_case_insensitive_dedup(session, clock, user):
    from sqlalchemy import select
    from app.agent import tools_more

    clock.set_local("2026-12-15 16:00")
    out1, act1 = await tools_more.add_list_items(
        session, user, {"list": "待办", "items": ["学 transformer"], "due": "2026-12-15"},
    )
    assert out1["ok"] is True
    assert out1["list"] == "待办"
    assert len(out1["added"]) == 1 and act1 is not None

    # 时间词清单名「今天」自动归入「待办」，且大小写不同的「学 Transformer」命中去重不新建
    out2, act2 = await tools_more.add_list_items(
        session, user, {"list": "今天", "items": ["学 Transformer"], "due": "2026-12-16"},
    )
    assert out2["ok"] is True
    assert out2["list"] == "待办"
    assert out2["added"] == []
    assert len(out2["already_exists"]) == 1
    assert act2 is None  # 未新建不产生 list_added 撤销记录

    # 主题分组「工作」保留，时间词「这几天」归入「待办」
    out3, _ = await tools_more.add_list_items(session, user, {"list": "工作", "items": ["写周报"]})
    out4, _ = await tools_more.add_list_items(session, user, {"list": "这几天", "items": ["注册运营账号"], "due": "2026-12-18"})
    assert out3["list"] == "工作"
    assert out4["list"] == "待办"

    rows = (await session.execute(select(ListItem).where(ListItem.user_id == user.id).order_by(ListItem.id))).scalars().all()
    assert [(r.list_name, r.content, r.due) for r in rows] == [
        ("待办", "学 transformer", "2026-12-16"),
        ("工作", "写周报", None),
        ("待办", "注册运营账号", "2026-12-18"),
    ]


async def test_possible_duplicates_hint_and_merge_update_tools(session, clock, user):
    from sqlalchemy import select
    from app.agent import tools_more
    from app.models import FocusSession

    clock.set_local("2026-12-15 16:00")
    await tools_more.add_list_items(session, user, {"list": "待办", "items": ["学习并应用一下 transformer 的模型"]})
    await tools_more.add_list_items(session, user, {"list": "待办", "items": ["改简历"], "due": "2026-12-15"})

    # 语义近重复：应返回 possible_duplicates 提示
    out_t, _ = await tools_more.add_list_items(session, user, {"list": "待办", "items": ["学 transformer"], "due": "2026-12-15"})
    assert any("transformer" in d["content"].lower() for d in out_t.get("possible_duplicates") or [])

    out_r, _ = await tools_more.add_list_items(
        session, user, {"list": "今天", "items": ["改一份专门投量化的简历"], "due": "2026-12-15"},
    )
    assert out_r["list"] == "待办"
    assert any(d["content"] == "改简历" for d in out_r.get("possible_duplicates") or [])

    # 不相关的「发简历找实习」不应误报为「改简历」的重复项
    out_u, _ = await tools_more.add_list_items(session, user, {"list": "待办", "items": ["发简历找实习"], "due": "2026-12-16"})
    assert not any(d["content"] == "改简历" for d in out_u.get("possible_duplicates") or [])

    rows = (await session.execute(select(ListItem).where(ListItem.user_id == user.id).order_by(ListItem.id))).scalars().all()
    t_ids = [r.id for r in rows if "transformer" in r.content.lower()]
    assert len(t_ids) == 2

    # 挂一条 FocusSession 在即将被合并删掉的条目上，验证引用迁移
    fs = FocusSession(
        user_id=user.id, item_id=t_ids[1], title="学 transformer",
        planned_min=25, ends_at=clock.now + timedelta(minutes=25), status="done",
    )
    session.add(fs)
    await session.flush()

    from app.agent import registry
    from app.services import activities

    assert registry.GROUP_OF["update_list_item"] == "core"
    assert registry.GROUP_OF["merge_list_items"] == "core"

    merged, act = await tools_more.merge_list_items(
        session, user, {"item_ids": t_ids, "content": "学习并应用 transformer 模型"},
    )
    assert merged["ok"] is True
    assert merged["kept"]["id"] == t_ids[0]
    assert merged["kept"]["list"] == "待办"
    assert merged["kept"]["due"] == "今天"  # 继承了第二条的 2026-12-15
    assert merged["merged_count"] == 2
    assert act["merged"]["kept"] == "学习并应用 transformer 模型"
    desc = activities.describe(act)
    assert desc is not None and desc[0] == "list_merged"

    await session.refresh(fs)
    assert fs.item_id == t_ids[0]

    # update_list_item 更新文案与日期
    upd, _ = await tools_more.update_list_item(
        session, user, {"item_id": t_ids[0], "content": "学习并实战 transformer 模型", "due": "2026-12-17"},
    )
    assert upd["item"]["content"] == "学习并实战 transformer 模型"
    assert upd["item"]["due"] == "后天"

    # check_list_items 大小写不敏感匹配
    chk, _ = await tools_more.check_list_items(session, user, {"items": ["学习并实战 TRANSFORMER 模型"]})
    assert chk["done"] == ["学习并实战 transformer 模型"]


async def test_prompts_show_all_open_lists_and_nightly_consolidate_merges_todos(session, clock, user, monkeypatch):
    from sqlalchemy import select
    from app.agent import consolidate, prompts

    clock.set_local("2026-12-16 21:30")
    i1 = ListItem(user_id=user.id, list_name="待办", content="学习并应用一下 transformer 的模型", due=None)
    i2 = ListItem(user_id=user.id, list_name="待办", content="学 transformer", due="2026-12-15")
    i3 = ListItem(user_id=user.id, list_name="今天", content="学 Transformer", due="2026-12-15")
    session.add_all([i1, i2, i3])
    await session.flush()

    prompt_text = await prompts.system_prompt(session, user, "oa")
    assert f"[l{i1.id}] 学习并应用一下 transformer 的模型" in prompt_text
    assert f"[l{i2.id}] 学 transformer" in prompt_text

    # briefing 使用的 render_todo(with_ids=False) 不暴露 [l编号]
    brief_text = records.render_todo(await records.todo_day(session, user))
    assert "[l" not in brief_text

    # 夜间整理通过同一次 JSON 调用合并重复待办
    async def fake_complete(messages, model=None):
        assert f"{i1.id} | 待办 | 无日期 | 学习并应用一下 transformer 的模型" in messages[0]["content"]
        return (
            '{"merge_todos": [{"ids": [%d, %d, %d], "content": "学习并应用 transformer 模型", "list": "待办", "due": "2026-12-15"}]}'
            % (i1.id, i2.id, i3.id)
        )

    monkeypatch.setattr(consolidate.llm, "complete", fake_complete)
    res = await consolidate.consolidate(session, user)
    assert res["merged_todos"] == 1

    remaining = (await session.execute(select(ListItem).where(ListItem.user_id == user.id))).scalars().all()
    assert len(remaining) == 1
    assert remaining[0].list_name == "待办"
    assert remaining[0].content == "学习并应用 transformer 模型"
    assert remaining[0].due == "2026-12-15"
