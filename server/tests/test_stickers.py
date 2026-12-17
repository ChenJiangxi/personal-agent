"""表情包多样性与轮换测试：验证常见动作、情绪、批量完成与最近去重。"""

from types import SimpleNamespace

import pytest

from app.services import stickers


@pytest.fixture(autouse=True)
def reset_sticker_state(monkeypatch):
    stickers._last.clear()
    stickers._recent.clear()
    monkeypatch.setattr(stickers, "enabled", lambda: True)


def _user(uid: int = 101):
    return SimpleNamespace(id=uid, timezone="Asia/Shanghai")


def test_consecutive_reminders_rotate_without_repeating():
    u = _user(101)
    seen = []
    for _ in range(3):
        key = stickers.for_turn(u, "明天提醒我开会", [{"type": "reminder_created"}])
        assert key in {"onit", "noted", "okay"}
        stickers.take(u.id, key, force=True)
        seen.append(key)
    assert len(set(seen)) == 3


def test_list_changed_actions_and_batch_done_priority():
    u = _user(102)
    # 批量完成 3 件以上（即使同时保存日记），应走庆祝池而非 noted
    k_big = stickers.for_turn(
        u,
        "五件都完成了",
        [
            {"type": "list_changed", "done": ["a", "b", "c", "d", "e"]},
            {"type": "journal_saved"},
        ],
    )
    assert k_big in {"party", "praise", "done"}

    # 单项完成
    k_one = stickers.for_turn(u, "勾掉改简历", [{"type": "list_changed", "done": ["改简历"]}])
    assert k_one in {"done", "praise", "party", "okay"}

    # 新增待办、合并待办、删待办
    k_add = stickers.for_turn(u, "记个待办", [{"type": "list_changed", "added": ["学 transformer"]}])
    assert k_add in {"noted", "onit", "okay"}

    k_merge = stickers.for_turn(u, "合并重复任务", [{"type": "list_changed", "merged": {"kept": "x", "removed": ["y"]}}])
    assert k_merge in {"okay", "done", "onit"}

    k_rm = stickers.for_turn(u, "删掉那个", [{"type": "list_changed", "removed": ["运营"]}])
    assert k_rm in {"okay", "done"}


def test_empathy_and_celebrate_override_generic_actions():
    u = _user(103)
    # 面试没过 + 顺手建新提醒：优先给情绪安慰/加油，不给冰冷的 onit
    k_sad = stickers.for_turn(
        u,
        "卡方面试寄了，周日前完成太衍的笔试",
        [{"type": "list_changed", "added": ["完成太衍的笔试"]}, {"type": "reminder_created"}, {"type": "reminder_created"}],
    )
    assert k_sad in {"love", "rest", "cheer"}

    k_win = stickers.for_turn(u, "拿到 offer 啦！", [{"type": "memory_saved"}])
    assert k_win in {"party", "praise", "love"}


def test_search_memory_confused_and_requested_diversity():
    u = _user(104)
    assert stickers.for_turn(u, "帮我查一下截止时间", [{"type": "searched"}]) in {"search", "think", "okay"}
    assert stickers.for_turn(u, "记住这件事", [{"type": "memory_saved"}]) in {"noted", "think", "okay"}
    assert stickers.for_turn(u, "啥？", []) in {"huh", "think"}

    # 连续主动要 5 次表情，前 4 次互不重复，且第 5 次不与第 4 次相同
    picks = []
    for _ in range(5):
        k = stickers.for_turn(u, "发个表情包", [])
        assert k in stickers.KEYS
        stickers.take(u.id, k, force=True)
        picks.append(k)
    assert len(set(picks[:4])) == 4
    assert picks[4] != picks[3]
