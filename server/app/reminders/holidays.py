"""中国法定节假日和调休，给「工作日」提醒用。

数据来自国务院办公厅每年的放假通知，整理自开源项目 holiday-cn（MIT）。
- 仓库里自带已公布的年份（cn_holidays.json）。
- 运行时每天检查一次今年和明年，有新数据（比如年底公布了下一年的安排）就下载、存到 data/holidays/，
  并重算所有「工作日」提醒的下次时间。下载地址可用 HOLIDAY_DATA_URL 改，{year} 会替换成年份。
- 某一年还没公布时，那一年按周一到周五算。
"""

import json
import logging
import time
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

BUNDLED = Path(__file__).with_name("cn_holidays.json")
CHECK_EVERY = 24 * 3600
_off: dict[str, str] = {}
_work: dict[str, str] = {}
_years: set[int] = set()
_last_check = 0.0


def _merge(data: dict) -> None:
    for y, v in data.items():
        _years.add(int(y))
        _off.update(v.get("off") or {})
        _work.update(v.get("work") or {})


def _cache_dir() -> Path:
    from ..config import get_settings

    url = get_settings().database_url
    base = Path(url.split("///", 1)[-1]).parent if url.startswith("sqlite") else Path("data")
    return base / "holidays"


def load() -> None:
    """启动时调用：读自带数据和下载过的缓存。"""
    _off.clear(), _work.clear(), _years.clear()
    _merge(json.loads(BUNDLED.read_text(encoding="utf-8")))
    d = _cache_dir()
    if d.is_dir():
        for f in sorted(d.glob("*.json")):
            try:
                _merge(json.loads(f.read_text(encoding="utf-8")))
            except ValueError:
                log.warning("节假日缓存 %s 读不了，跳过", f)


def known(year: int) -> bool:
    if not _years:
        load()
    return year in _years


def is_workday(d: date) -> bool:
    if not _years:
        load()
    key = d.isoformat()
    if key in _off:
        return False
    if key in _work:
        return True
    return d.isoweekday() <= 5


def holiday_name(d: date) -> str:
    return _off.get(d.isoformat(), "")


async def refresh() -> bool:
    """后台作业调用：今年或明年的数据还没有就去下载。有新数据返回 True。"""
    global _last_check
    if time.monotonic() - _last_check < CHECK_EVERY and _last_check:
        return False
    _last_check = time.monotonic()
    from ..config import get_settings

    url_tpl = get_settings().holiday_data_url
    if not url_tpl:
        return False
    import httpx

    this_year = date.today().year
    changed = False
    async with httpx.AsyncClient(timeout=15) as client:
        for y in (this_year, this_year + 1):
            if known(y):
                continue
            try:
                r = await client.get(url_tpl.replace("{year}", str(y)))
                if r.status_code != 200:
                    continue
                raw = r.json()
            except (httpx.HTTPError, ValueError) as e:
                log.info("下载 %s 年节假日失败：%s", y, e)
                continue
            days = raw.get("days") or []
            if not days:
                continue  # 还没公布
            data = {str(y): {
                "source": (raw.get("papers") or [""])[0],
                "off": {x["date"]: x["name"] for x in days if x.get("isOffDay")},
                "work": {x["date"]: x["name"] for x in days if not x.get("isOffDay")},
            }}
            d = _cache_dir()
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{y}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            _merge(data)
            log.info("拿到 %s 年节假日安排：放假 %s 天，调休上班 %s 天", y, len(data[str(y)]["off"]),
                     len(data[str(y)]["work"]))
            changed = True
    return changed
