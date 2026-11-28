"""重复规则和下一次触发时间。

repeat = {"freq": "daily" | "weekly" | "monthly" | "hourly" | "workdays", "time": "HH:MM",
          "weekdays": [1..7]（weekly，1=周一）, "day": 1..31（monthly，超过当月天数按最后一天）}

workdays 是中国法定工作日：跳过法定节假日，调休上班的周末照常（见 holidays.py）。
"""

import calendar
from datetime import date, datetime, timedelta

from ..timeutil import UTC, WEEKDAY_CN, tzinfo

FREQS = {"daily", "weekly", "monthly", "hourly", "workdays", "yearly"}


def normalize_repeat(repeat: dict) -> dict:
    """校验并整理模型给的 repeat；不合法时抛 ValueError（错误信息会回给模型）。"""
    freq = repeat.get("freq")
    if freq not in FREQS:
        raise ValueError("repeat.freq 只能是 daily / weekly / monthly / hourly / workdays / yearly")
    t = str(repeat.get("time", "")).strip()
    try:
        hh, mm = (int(x) for x in t.split(":")[:2])
        assert 0 <= hh < 24 and 0 <= mm < 60
    except Exception:  # noqa: BLE001
        raise ValueError("repeat.time 要 HH:MM 格式") from None
    out = {"freq": freq, "time": f"{hh:02d}:{mm:02d}", "weekdays": None, "day": None}
    if freq == "hourly":
        every = int(repeat.get("every") or 0)
        if not 1 <= every <= 24:
            raise ValueError("hourly 需要 every，取值 1-24（小时）")
        out["every"] = every
    if freq == "weekly":
        days = sorted({int(d) for d in (repeat.get("weekdays") or [])})
        if not days or any(d < 1 or d > 7 for d in days):
            raise ValueError("weekly 需要 weekdays，取值 1-7（1=周一）")
        out["weekdays"] = days
    if freq == "monthly":
        day = int(repeat.get("day") or 0)
        if not 1 <= day <= 31:
            raise ValueError("monthly 需要 day，取值 1-31")
        out["day"] = day
    if freq == "yearly":
        month, day = int(repeat.get("month") or 0), int(repeat.get("day") or 0)
        if not (1 <= month <= 12 and 1 <= day <= 31):
            raise ValueError("yearly 需要 month（1-12）和 day（1-31）")
        out["month"], out["day"] = month, day
    return out


def next_fire(repeat: dict, tz: str, after_utc: datetime) -> datetime:
    """严格晚于 after_utc 的下一次触发时间（UTC、不带时区）。"""
    zone = tzinfo(tz)
    after_local = after_utc.replace(tzinfo=UTC).astimezone(zone)
    hh, mm = (int(x) for x in repeat["time"].split(":"))

    def at(d: date) -> datetime:
        return datetime(d.year, d.month, d.day, hh, mm, tzinfo=zone)

    start = after_local.date()
    freq = repeat["freq"]
    if freq == "hourly":
        # 从前一天的 time 起，每 every 小时一次
        cand = at(start - timedelta(days=1))
        step = timedelta(hours=int(repeat["every"]))
        for _ in range(0, 60):
            if cand > after_local:
                return _utc(cand)
            cand = (cand.astimezone(UTC) + step).astimezone(zone)
    elif freq == "daily":
        for i in range(0, 3):
            cand = at(start + timedelta(days=i))
            if cand > after_local:
                return _utc(cand)
    elif freq == "workdays":
        from .holidays import is_workday

        for i in range(0, 40):  # 春节连休加前后周末也不会超过这个天数
            d = start + timedelta(days=i)
            if is_workday(d):
                cand = at(d)
                if cand > after_local:
                    return _utc(cand)
    elif freq == "weekly":
        days = set(repeat["weekdays"])
        for i in range(0, 15):
            d = start + timedelta(days=i)
            if d.isoweekday() in days:
                cand = at(d)
                if cand > after_local:
                    return _utc(cand)
    elif freq == "yearly":
        for y in range(start.year, start.year + 3):
            last = calendar.monthrange(y, repeat["month"])[1]  # 2 月 29 日在平年按 28 日
            cand = at(date(y, repeat["month"], min(repeat["day"], last)))
            if cand > after_local:
                return _utc(cand)
    elif freq == "monthly":
        y, m = start.year, start.month
        for _ in range(0, 26):
            last = calendar.monthrange(y, m)[1]
            cand = at(date(y, m, min(repeat["day"], last)))
            if cand > after_local:
                return _utc(cand)
            m += 1
            if m > 12:
                y, m = y + 1, 1
    raise ValueError(f"算不出下一次触发时间：{repeat}")


def _utc(local: datetime) -> datetime:
    return local.astimezone(UTC).replace(tzinfo=None)


def repeat_text(repeat: dict | None) -> str:
    if not repeat:
        return ""
    t = repeat["time"]
    freq = repeat["freq"]
    if freq == "hourly":
        return f"每 {repeat.get('every')} 小时"
    if freq == "daily":
        return f"每天 {t}"
    if freq == "monthly":
        return f"每月 {repeat['day']} 号 {t}"
    if freq == "workdays":
        return f"工作日 {t}"
    if freq == "yearly":
        return f"每年 {repeat['month']}月{repeat['day']}日 {t}"
    days = repeat["weekdays"]
    if days == [1, 2, 3, 4, 5]:
        return f"周一到周五 {t}"
    if days == [6, 7]:
        return f"周末 {t}"
    if days == [1, 2, 3, 4, 5, 6, 7]:
        return f"每天 {t}"
    return "每周" + "、".join(WEEKDAY_CN[d - 1] for d in days) + f" {t}"
