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


def add_minutes(dt: datetime, minutes: int) -> datetime:
    return dt + timedelta(minutes=minutes)
