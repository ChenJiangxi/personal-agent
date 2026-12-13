"""时间约定：数据库里一律存 UTC、不带时区的 datetime；给人和前端看时再换成用户时区。"""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
WEEKDAY_CN = "一二三四五六日"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def tzinfo(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def to_local(dt: datetime | None, tz: str) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC).astimezone(ZoneInfo(tz))


def iso_local(dt: datetime | None, tz: str) -> str | None:
    local = to_local(dt, tz)
    return local.isoformat(timespec="seconds") if local else None


def local_to_utc(local_naive: datetime, tz: str) -> datetime:
    return local_naive.replace(tzinfo=ZoneInfo(tz)).astimezone(UTC).replace(tzinfo=None)


def now_local(tz: str) -> datetime:
    return datetime.now(ZoneInfo(tz))


def parse_local(text: str) -> datetime:
    """解析模型给的本地时间，返回不带时区的 datetime。"""
    text = text.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text[:19] if fmt.endswith("%S") else text[:16], fmt)
        except ValueError:
            continue
    raise ValueError(f"时间格式不对：{text}，要 YYYY-MM-DD HH:MM")


def human_time(dt_utc: datetime | None, tz: str) -> str:
    """今天 08:55 / 明天 08:55 / 周三 08:55 / 12月3日 08:55"""
    if dt_utc is None:
        return ""
    local = to_local(dt_utc, tz)
    today = now_local(tz).date()
    d: date = local.date()
    hm = local.strftime("%H:%M")
    delta = (d - today).days
    if delta == 0:
        return f"今天 {hm}"
    if delta == 1:
        return f"明天 {hm}"
    if delta == 2:
        return f"后天 {hm}"
    if delta == -1:
        return f"昨天 {hm}"
    if 2 < delta < 7:
        return f"周{WEEKDAY_CN[local.weekday()]} {hm}"
    if local.year == today.year:
        return f"{local.month}月{local.day}日 {hm}"
    return f"{local.year}年{local.month}月{local.day}日 {hm}"


def describe_now(tz: str) -> str:
    n = now_local(tz)
    return f"{n:%Y-%m-%d} 周{WEEKDAY_CN[n.weekday()]} {n:%H:%M}"



_WEEK_PHRASE = __import__("re").compile(r"(这|本|下下|下)(个)?(周|星期|礼拜)([一二三四五六日天1-7])")
_DAY_NUM = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6,
            "1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 5, "7": 6}


def week_phrases(text: str, tz: str) -> list[str]:
    """用户这句话里「这周日」「下周三」「下下周一」算成具体日期（周一算一周的开始），给模型直接用。
    2026-12-13（周日）量过：模型自己算「下下周一」12 次错 5 次（算成周二）；给一整张日期表更糟（「这周日」12 次错 11 次）。"""
    today = now_local(tz).date()
    monday = today - timedelta(days=today.weekday())
    out = []
    for m in _WEEK_PHRASE.finditer(text or ""):
        weeks = {"这": 0, "本": 0, "下": 1, "下下": 2}[m.group(1)]
        d = monday + timedelta(weeks=weeks, days=_DAY_NUM[m.group(4)])
        line = f"「{m.group(0)}」是 {d.isoformat()}（周{WEEKDAY_CN[d.weekday()]}）" + ("，就是今天" if d == today else "")
        if line not in out:
            out.append(line)
    return out


def add_minutes(dt: datetime, minutes: int) -> datetime:
    return dt + timedelta(minutes=minutes)
