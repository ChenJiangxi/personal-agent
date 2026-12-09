"""邀请朋友：填码 + 完成首次设置后双方各加天数、只发一次；不能填自己的码；
邀请人次数有上限，注销被邀请人、同一个微信号重新注册也绕不过；会员制关着时整个功能不生效。"""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models import User
from app.services import account, referral

from .helpers import reload


@pytest.fixture
def referral_on(settings, monkeypatch):
    monkeypatch.setattr(settings, "membership_enabled", True)
    monkeypatch.setattr(settings, "referral_days", 7)
    monkeypatch.setattr(settings, "referral_max_per_user", 20)
    return settings


async def invite(s, friend: User, code: str) -> int:
    """朋友填码，然后完成首次设置。返回朋友拿到的天数。"""
    assert await referral.attach(s, friend, code) == ""
    friend.onboarded = True
    days = await referral.maybe_reward(s, friend)
    await s.commit()
    return days


async def test_attach_then_onboard_rewards_both_once(session, clock, referral_on, new_user):
    inviter = await new_user()
    code = await referral.code_of(session, inviter)
    friend = await new_user(onboarded=False)

    assert await referral.attach(session, friend, code) == ""
    assert friend.referred_by == inviter.id
    assert await referral.maybe_reward(session, friend) == 0  # 还没完成首次设置，先不发

    friend.onboarded = True
    assert await referral.maybe_reward(session, friend) == 7
    await session.commit()
    assert await referral.maybe_reward(session, friend) == 0  # 再调一次不重复发
    await session.commit()

    week_later = clock.now + timedelta(days=7)
    friend, inviter = await reload(session, friend), await reload(session, inviter)
    assert friend.member_until == week_later
    assert inviter.member_until == week_later
    assert inviter.referral_count == 1


async def test_own_code_is_rejected(session, referral_on, new_user):
    me = await new_user(onboarded=False)
    code = await referral.code_of(session, me)
    assert await referral.attach(session, me, code) == "不能填自己的邀请码"
    assert me.referred_by is None


async def test_inviter_cap_survives_deleting_and_recreating_invitee(session, clock, referral_on, monkeypatch,
                                                                    new_user):
    monkeypatch.setattr(referral_on, "referral_max_per_user", 1)
    inviter = await new_user()
    code = await referral.code_of(session, inviter)

    first = await new_user(onboarded=False, unionid="union-same", mp_openid="mp-first")
    assert await invite(session, first, code) == 7

    # 被邀请的人注销，再用同一个微信号注册
    await account.delete_user(session, first)
    await session.commit()
    again = await new_user(onboarded=False, unionid="union-same", mp_openid="mp-again")
    assert await referral.attach(session, again, code) == "这个微信号已经领过邀请奖励"
    # 就算绕过填码直接挂上邀请人，发奖时也会被拦下
    again.referred_by, again.onboarded = inviter.id, True
    assert await referral.maybe_reward(session, again) == 0
    await session.commit()

    # 真正的新朋友：朋友照样拿，邀请人已到上限不再加
    other = await new_user(onboarded=False)
    assert await invite(session, other, code) == 7

    inviter, again = await reload(session, inviter), await reload(session, again)
    assert inviter.referral_count == 1  # 注销被邀请人不回退
    assert inviter.member_until == clock.now + timedelta(days=7)  # 只加过一次
    assert again.member_until is None


@pytest.mark.parametrize("membership_enabled, referral_days", [(False, 7), (True, 0)])
async def test_disabled_when_membership_off(session, settings, monkeypatch, new_user, membership_enabled,
                                            referral_days):
    monkeypatch.setattr(settings, "membership_enabled", membership_enabled)
    monkeypatch.setattr(settings, "referral_days", referral_days)
    inviter = await new_user()
    code = await referral.code_of(session, inviter)
    friend = await new_user(onboarded=False)

    assert await referral.attach(session, friend, code) == "邀请活动没开"
    friend.referred_by, friend.onboarded = inviter.id, True
    assert await referral.maybe_reward(session, friend) == 0
    assert friend.member_until is None and inviter.member_until is None


async def test_login_with_code_then_onboard_through_api(session, referral_on, wechat):
    """走接口：带邀请码登录 → PATCH /api/me onboarded=true 时发奖；重复提交不重复发。"""
    from app.main import app  # 不跑 lifespan：不起提醒引擎和后台作业

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        async def login(code: str, ref: str | None = None) -> dict:
            r = await c.post("/api/auth/login", json={"code": code, "privacy_version": "v1", "ref": ref})
            assert r.status_code == 200, r.text
            return {"Authorization": f"Bearer {r.json()['token']}"}

        inviter = await login("inviter")
        assert (await c.patch("/api/me", json={"onboarded": True}, headers=inviter)).status_code == 200
        code = (await c.get("/api/referral", headers=inviter)).json()["code"]

        friend = await login("friend", ref=code)
        for _ in range(2):  # 首次设置提交两次
            r = await c.patch("/api/me", json={"onboarded": True, "agent_name": "小柴"}, headers=friend)
            assert r.status_code == 200, r.text
        assert r.json()["user"]["is_member"] is True

        status = (await c.get("/api/referral", headers=inviter)).json()
        assert (status["joined"], status["rewarded"], status["earned_days"]) == (1, 1, 7)

    users = {u.mp_openid: u for u in (await session.execute(select(User))).scalars()}
    a, b = users["mp-inviter"], users["mp-friend"]
    assert b.referred_by == a.id and a.referral_count == 1
    # 两边各加了 7 天（只加一次：差不多正好 7 天，不是 14 天）
    for u in (a, b):
        left = u.member_until - u.created_at
        assert timedelta(days=6, hours=23) < left < timedelta(days=7, hours=1)
