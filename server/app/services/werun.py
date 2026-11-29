"""微信运动：步数只能由小程序拿到加密数据交给服务端解开（服务端自己拿不到），所以每次用户打开「今天」页时同步一次。

解密：先 wx.login 拿 code，服务端用它换会话密钥（顺便核对是同一个微信），再按 AES-128-CBC 解开 wx.getWeRunData 的数据。
数据里是最近 30 天每天 0 点的时间戳和步数。
"""

import base64
import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import StepDay, User
from ..timeutil import WEEKDAY_CN, now_local, to_local, utcnow

MAX_STEPS = 200_000


class WeRunError(Exception):
    pass


def decrypt(session_key: str, encrypted: str, iv: str) -> dict:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    try:
        key, raw, ivb = base64.b64decode(session_key), base64.b64decode(encrypted), base64.b64decode(iv)
        dec = Cipher(algorithms.AES(key), modes.CBC(ivb)).decryptor()
        data = dec.update(raw) + dec.finalize()
        pad = data[-1]
        if not 1 <= pad <= 32:
            raise ValueError("padding")
        out = json.loads(data[:-pad].decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        raise WeRunError("微信运动数据解不开，重新进一下「今天」页再试") from e
    if (out.get("watermark") or {}).get("appid") != get_settings().mp_appid:
        raise WeRunError("这份数据不是本小程序的")
    return out


async def sync(s: AsyncSession, user: User, code: str, encrypted: str, iv: str) -> dict:
    from ..wechat import mp

    try:
        info = await mp.code2session(code)
    except Exception as e:  # noqa: BLE001
        raise WeRunError("登录信息过期了，重新进一下「今天」页再试") from e
    if info.get("openid") != user.mp_openid:
        raise WeRunError("微信账号对不上")
    data = decrypt(info.get("session_key") or "", encrypted, iv)
    rows = {}
    for it in data.get("stepInfoList") or []:
        try:
            # 微信给的是北京时间每天 0 点的时间戳，按北京时间取日期（按用户时区换，东八区以西会错到前一天）
            day = to_local(datetime.fromtimestamp(int(it["timestamp"]), UTC).replace(tzinfo=None), "Asia/Shanghai").strftime("%Y-%m-%d")
            rows[day] = max(0, min(MAX_STEPS, int(it.get("step") or 0)))
        except (KeyError, TypeError, ValueError):
            continue
    from .usage import _insert

    insert = _insert(s)
    for day, steps in rows.items():
        # 今天页和我的页可能同时触发同步：用数据库的 upsert，不怕撞车
        await s.execute(insert(StepDay).values(user_id=user.id, day=day, steps=steps, updated_at=utcnow())
                        .on_conflict_do_update(index_elements=["user_id", "day"],
                                               set_={"steps": steps, "updated_at": utcnow()}))
    user.werun, user.werun_synced_at = True, utcnow()
    await s.flush()
    await _auto_checkin(s, user, rows)
    return await steps_out(s, user)


_GOAL_RX = re.compile(r"(\d+(?:\.\d+)?)\s*(万|千|k|K)?\s*步")
_WALK_RX = re.compile(r"步数|走路|万步|走.{0,6}步")


def habit_goal(name: str, default: int) -> int:
    """从习惯名里取步数目标：数字要紧挨着「步」（「8000 步」「1万步」「1.5万步」）。
    没写数字的，只有像走路的习惯（「每天走路」「步数达标」）才用每日目标；「跑步 30 分钟」不算。"""
    m = _GOAL_RX.search(name or "")
    if m:
        mult = {"万": 10000, "千": 1000, "k": 1000, "K": 1000}.get(m.group(2) or "", 1)
        return int(float(m.group(1)) * mult)
    return default if _WALK_RX.search(name or "") else 0


async def _auto_checkin(s: AsyncSession, user: User, rows: dict[str, int]) -> None:
    """走路类的习惯（如「每天走 8000 步」），当天步数够了自动打卡。"""
    from ..models import Habit, HabitCheckin
    from .usage import _insert

    insert = _insert(s)
    habits = (await s.execute(select(Habit).where(Habit.user_id == user.id, Habit.archived.is_(False)))).scalars().all()
    since = (now_local(STEP_TZ).date() - timedelta(days=6)).isoformat()
    for h in habits:
        goal = habit_goal(h.name, user.step_goal or 0)
        if not goal:
            continue
        for day, steps in rows.items():
            if steps >= goal and day >= since:
                await s.execute(insert(HabitCheckin).values(habit_id=h.id, user_id=user.id, day=day, created_at=utcnow())
                                .on_conflict_do_nothing(index_elements=["habit_id", "day"]))
    await s.flush()


async def days(s: AsyncSession, user: User, start: str, end: str) -> dict[str, int]:
    rows = (await s.execute(select(StepDay.day, StepDay.steps).where(
        StepDay.user_id == user.id, StepDay.day >= start, StepDay.day <= end))).all()
    return dict(rows)


def _ago(dt, tz: str) -> str:
    if dt is None:
        return ""
    mins = int((utcnow() - dt).total_seconds() // 60)
    if mins < 1:
        return "刚刚"
    if mins < 60:
        return f"{mins} 分钟前"
    if mins < 24 * 60:
        return f"{mins // 60} 小时前"
    return to_local(dt, tz).strftime("%m月%d日")


STEP_TZ = "Asia/Shanghai"  # 微信运动按北京时间的自然日算步数


async def steps_out(s: AsyncSession, user: User) -> dict:
    today = now_local(STEP_TZ).date()
    month = await days(s, user, (today - timedelta(days=29)).isoformat(), today.isoformat())
    goal = user.step_goal or 0
    week = []
    for i in range(6, -1, -1):
        d = today - timedelta(days=i)
        st = month.get(d.isoformat())
        week.append({"day": d.isoformat(), "label": WEEKDAY_CN[d.weekday()], "steps": st,
                     "hit": bool(goal and st is not None and st >= goal)})
    known = [x["steps"] for x in week if x["steps"] is not None]
    best = max(month.items(), key=lambda kv: kv[1]) if month else None
    streak = 0
    d = today if month.get(today.isoformat(), 0) >= goal > 0 else today - timedelta(days=1)
    while goal and month.get(d.isoformat(), -1) >= goal:
        streak += 1
        d -= timedelta(days=1)
    t = month.get(today.isoformat())
    return {
        "today": t, "goal": goal, "pct": min(100, round(t * 100 / goal)) if goal and t is not None else None,
        "synced_at_text": _ago(user.werun_synced_at, user.timezone), "days": week,
        "avg_7d": round(sum(known) / len(known)) if known else None,
        "best": {"day": best[0], "steps": best[1]} if best else None, "streak": streak,
    }


async def yesterday(s: AsyncSession, user: User) -> int | None:
    d = (now_local(STEP_TZ).date() - timedelta(days=1)).isoformat()
    return (await days(s, user, d, d)).get(d)
