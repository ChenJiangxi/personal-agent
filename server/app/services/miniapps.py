"""跳到别的小程序去办（打车、点外卖、买火车票、交电费……）：聊天里出一个按钮，用户点了才跳（微信会再弹一次确认）。

appId 只放在公开、可信来源核对过的；对方小程序不一定支持预填，所以要带的内容（目的地、户号）先复制到剪贴板，
跳过去让用户粘贴。服务端配置 MINI_PROGRAMS（JSON 数组 [{key, name, app_id, path?, aliases?}]）可以补充或覆盖。
"""

import json
import logging

from ..config import get_settings

log = logging.getLogger(__name__)

# 核对过来源的才放进来（2026-11-30 查：腾讯应用宝的小程序详情页 sj.qq.com/appdetail/<appId> 能把 appId 和名字对上，
# 再加开源项目里实际调用的记录）。只开首页：各家都没有公开「预填目的地、搜索词」的页面路径。
# 网上国网、高德、大众点评没找到可信来源，不放；要用的话在 MINI_PROGRAMS 里自己加。
DEFAULTS: list[dict] = [
    {"key": "didi", "name": "滴滴出行", "app_id": "wxaf35009675aa0b2a", "aliases": ["滴滴", "打车", "叫车", "网约车"]},
    {"key": "meituan", "name": "美团", "app_id": "wxde8ac0a21135c07d", "aliases": ["团购", "美团团购"]},
    {"key": "meituan_waimai", "name": "美团外卖", "app_id": "wx2c348cf579062e56", "aliases": ["外卖", "点外卖"]},
    {"key": "eleme", "name": "饿了么", "app_id": "wxece3a9a4c82f58c9", "aliases": ["饿了么外卖"]},
    {"key": "12306", "name": "铁路12306", "app_id": "wxa51f55ab3b2655b9", "aliases": ["12306", "火车票", "高铁票", "铁路"]},
    {"key": "jd", "name": "京东", "app_id": "wx91d27dbf599dff74", "aliases": ["京东购物"]},
    {"key": "ctrip", "name": "携程旅行", "app_id": "wx0e6ed4f51db9d078", "aliases": ["携程", "机票", "订酒店"]},
    {"key": "sf", "name": "顺丰速运", "app_id": "wxd4185d00bf7e08ac", "aliases": ["顺丰", "寄快递"]},
]


def presets() -> list[dict]:
    out = {p["key"]: p for p in DEFAULTS}
    raw = get_settings().mini_programs
    if raw:
        try:
            for p in json.loads(raw):
                if isinstance(p, dict) and p.get("key") and p.get("app_id") and p.get("name"):
                    out[p["key"]] = {**out.get(p["key"], {}), **p}
        except ValueError:
            log.warning("MINI_PROGRAMS 不是合法的 JSON，忽略")
    return list(out.values())


def find(name: str) -> dict | None:
    """完全对上的优先；否则取被提到的最长的名字（「美团外卖」对上美团外卖，不对上美团）。"""
    name = (name or "").strip().lower()
    if not name:
        return None
    best, best_score = None, 0
    for p in presets():
        for n in [p["key"], p["name"], *(p.get("aliases") or [])]:
            n = n.lower()
            score = 1000 if name == n else (len(n) if len(n) >= 2 and n in name else 0)
            if score > best_score:
                best, best_score = p, score
    return best


def menu() -> str:
    ps = presets()
    return "、".join(f"{p['name']}（{p['key']}）" for p in ps) if ps else ""
