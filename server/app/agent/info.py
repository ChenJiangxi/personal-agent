"""联网信息：搜索、天气、读网页。都返回给模型看的简短文字或结构，出错时返回说明而不抛错。"""

import asyncio
import html
import ipaddress
import logging
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"


# ---------- 搜索 ----------

def _plain(text: str) -> str:
    """搜索摘要里的 <strong> 之类标签去掉。"""
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


async def web_search(query: str, count: int = 6, recent: bool = False) -> dict:
    """recent=True：只要最近几天的（话题订阅用）。"""
    st = get_settings()
    provider = (st.search_provider or "").strip().lower()
    key = st.search_api_key or (st.llm_api_key if provider == "deepseek" else "")
    if not provider or not key:
        return {"ok": False, "error": "还没配置联网搜索"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as c:
            if provider == "deepseek":
                base = (st.llm_base_url or "https://api.deepseek.com").rstrip("/").removesuffix("/v1")
                resp = await c.post(
                    f"{base}/v1/tools/search",
                    json={"query": query.strip()[:128], "count": max(1, min(50, count)), "need_content": False},
                    headers={"Authorization": f"Bearer {key}"},
                )
                if resp.status_code != 200:
                    log.warning("DeepSeek 搜索 HTTP %s: %s", resp.status_code, resp.text[:200])
                    return {"ok": False, "error": "搜索服务暂时不可用"}
                items = resp.json().get("results") or []
                results = [
                    {
                        "title": _plain(r.get("title") or ""),
                        "url": r.get("url") or "",
                        "snippet": _plain(r.get("summary") or r.get("snippet") or "")[:500],
                        "date": "",
                    }
                    for r in items[:count]
                ]
                return {"ok": True, "results": results}
            if provider == "bocha":
                resp = await c.post(
                    "https://api.bochaai.com/v1/web-search",
                    json={"query": query, "freshness": "oneWeek" if recent else "noLimit", "summary": True, "count": count},
                    headers={"Authorization": f"Bearer {key}"},
                )
                data = resp.json()
                pages = (((data.get("data") or {}).get("webPages") or {}).get("value")) or []
                results = [
                    {
                        "title": p.get("name", ""),
                        "url": p.get("url", ""),
                        "snippet": (p.get("summary") or p.get("snippet") or "")[:500],
                        "date": p.get("datePublished") or "",
                    }
                    for p in pages[:count]
                ]
                return {"ok": True, "results": results}
            if provider == "tavily":
                resp = await c.post(
                    "https://api.tavily.com/search",
                    json={"api_key": st.search_api_key, "query": query, "max_results": count, "include_answer": True,
                          **({"topic": "news", "days": 3} if recent else {})},
                    headers={"Authorization": f"Bearer {st.search_api_key}"},
                )
                data = resp.json()
                results = [
                    {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("content") or "")[:500],
                     "date": r.get("published_date") or ""}
                    for r in (data.get("results") or [])[:count]
                ]
                return {"ok": True, "answer": data.get("answer") or "", "results": results}
            if provider == "brave":
                # Brave Search：海外服务器、开发时用；国内服务器多半连不上，正式上线用博查
                cjk = any("\u4e00" <= ch <= "\u9fff" for ch in query)
                resp = await c.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": count, **({"search_lang": "zh-hans"} if cjk else {}),
                            **({"freshness": "pw"} if recent else {})},
                    headers={"X-Subscription-Token": st.search_api_key, "Accept": "application/json"},
                )
                if resp.status_code != 200:
                    log.warning("Brave 搜索 HTTP %s", resp.status_code)
                    return {"ok": False, "error": "搜索服务暂时不可用"}
                items = ((resp.json().get("web") or {}).get("results")) or []
                results = [
                    {"title": _plain(r.get("title") or ""), "url": r.get("url", ""),
                     "snippet": _plain(r.get("description") or "")[:500], "date": r.get("page_age") or r.get("age") or ""}
                    for r in items[:count]
                ]
                return {"ok": True, "results": results}
    except Exception as e:  # noqa: BLE001
        log.warning("搜索失败：%s", e)
        return {"ok": False, "error": "搜索服务暂时不可用"}
    return {"ok": False, "error": f"不认识的搜索服务 {provider}"}


async def geocode_address(address: str, city: str = "") -> tuple[float, float] | None:
    """地址 → 坐标（腾讯位置服务，要配 MAP_KEY）。没配或查不到返回 None，前端就只能复制地址。"""
    st = get_settings()
    address = (address or "").strip()
    if not st.map_key or not address:
        return None
    full = address if not city or city in address else f"{city}{address}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=5.0)) as c:
            resp = await c.get("https://apis.map.qq.com/ws/geocoder/v1/", params={"address": full[:120], "key": st.map_key})
            data = resp.json()
        if data.get("status") != 0:
            return None
        loc = (data.get("result") or {}).get("location") or {}
        return float(loc["lat"]), float(loc["lng"])
    except Exception as e:  # noqa: BLE001
        log.warning("地址换坐标失败：%s", e.__class__.__name__)
        return None


# ---------- 天气（Open-Meteo，免费、无需密钥） ----------

WMO = {
    0: "晴", 1: "大部晴朗", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "小毛毛雨", 53: "毛毛雨", 55: "大毛毛雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "中阵雨", 82: "强阵雨", 85: "阵雪", 86: "大阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷阵雨伴冰雹",
}


async def geocode(city: str) -> dict | None:
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as c:
        resp = await c.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "zh", "format": "json"},
        )
    results = resp.json().get("results") or []
    if not results:
        return None
    r = results[0]
    return {"name": r.get("name") or city, "lat": r["latitude"], "lon": r["longitude"]}


async def weather(lat: float, lon: float, days: int = 3) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": max(1, min(7, days)),
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0)) as c:
        resp = await c.get("https://api.open-meteo.com/v1/forecast", params=params)
    d = resp.json()
    cur = d.get("current") or {}
    daily = d.get("daily") or {}
    out_days = []
    for i, day in enumerate(daily.get("time") or []):
        out_days.append(
            {
                "date": day,
                "weather": WMO.get((daily.get("weather_code") or [None])[i], "未知"),
                "low": (daily.get("temperature_2m_min") or [None])[i],
                "high": (daily.get("temperature_2m_max") or [None])[i],
                "rain_chance": (daily.get("precipitation_probability_max") or [None])[i],
            }
        )
    for i, d in enumerate(out_days):
        d["icon"] = weather_icon((daily.get("weather_code") or [None])[i])
    return {
        "now": {"temp": cur.get("temperature_2m"), "weather": WMO.get(cur.get("weather_code"), "未知"),
                "icon": weather_icon(cur.get("weather_code"), night=not cur.get("is_day", 1))},
        "days": out_days,
    }


def weather_card(city: str, w: dict) -> dict:
    """给前端天气卡片和早报用的形状（见 docs/api.md 的 Weather）。"""
    labels = ["今天", "明天", "后天"]
    days = []
    for i, d in enumerate(w.get("days") or []):
        days.append({"date": d["date"], "label": labels[i] if i < 3 else d["date"][5:], "text": d["weather"],
                     "icon": d.get("icon", "cloud"), "high": _r(d.get("high")), "low": _r(d.get("low")),
                     "rain_chance": d.get("rain_chance")})
    first = days[0] if days else {}
    now = w.get("now") or {}
    return {"city": city or "", "temp": _r(now.get("temp")), "text": now.get("weather") or "",
            "icon": now.get("icon", "cloud"), "high": first.get("high"), "low": first.get("low"),
            "rain_chance": first.get("rain_chance"), "days": days[:3]}


def _r(v):
    return None if v is None else round(v)


def weather_icon(code, night: bool = False) -> str:
    """WMO 天气代码 → 前端软陶天气图标（assets/clay/wx-<icon>.png）。"""
    if code is None:
        return "cloud"
    if code in (0, 1):
        return "moon" if night else ("sun" if code == 0 else "partly")
    if code == 2:
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "rain"


# ---------- 读网页 ----------

def _public_host(host: str) -> bool:
    """预检查只允许公网地址；实际连接的固定 IP 还会由安全代理再次独立校验。"""
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        return ip.is_global
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, 0, socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    try:
        ips = [ipaddress.ip_address(info[4][0]) for info in infos]
    except ValueError:
        return False
    return bool(ips) and all(ip.is_global for ip in ips)


async def read_webpage(url: str, limit: int = 6000) -> dict:
    current = url.strip()
    # 本地代理把「DNS 校验」和「实际连接」绑在一起：HTTPS 仍按原域名验证 SNI/证书，
    # 但 socket 只连刚刚校验过的 IP；代理之外的系统代理和 DNS 不再参与。
    from .browser import PROXY_PORTS, _proxy_conn

    proxy = await asyncio.start_server(_proxy_conn, "127.0.0.1", 0)
    port = proxy.sockets[0].getsockname()[1]
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=6.0),
            headers={"User-Agent": UA},
            proxy=f"http://127.0.0.1:{port}",
            trust_env=False,
        ) as c:
            for _ in range(4):
                u = urlparse(current)
                if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
                    return {"ok": False, "error": "只能读 http/https 网页"}
                if (u.port or (443 if u.scheme == "https" else 80)) not in PROXY_PORTS:
                    return {"ok": False, "error": "这个端口不能访问"}
                if not await asyncio.to_thread(_public_host, u.hostname):
                    return {"ok": False, "error": "这个地址不能访问"}
                async with c.stream("GET", current, follow_redirects=False) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                        current = urljoin(current, resp.headers["location"])
                        continue
                    if resp.status_code != 200:
                        return {"ok": False, "error": f"网页返回 {resp.status_code}"}
                    ctype = resp.headers.get("content-type", "")
                    if "html" not in ctype and "text" not in ctype:
                        return {"ok": False, "error": "不是网页"}
                    content = bytearray()
                    async for chunk in resp.aiter_bytes(65536):
                        content.extend(chunk)
                        if len(content) >= 2_000_000:
                            break
                    raw = bytes(content[:2_000_000]).decode(resp.encoding or "utf-8", "replace")
                    break
            else:
                return {"ok": False, "error": "跳转太多次"}
    except Exception as e:  # noqa: BLE001
        log.warning("读网页失败 %s：%s", url, e)
        return {"ok": False, "error": "打不开这个网页"}
    finally:
        proxy.close()
        await proxy.wait_closed()
    # 网页转文字放线程里并限时：恶意构造的页面能让正则跑很久，不能卡住整个进程
    try:
        title, text = await asyncio.wait_for(asyncio.to_thread(_html_to_text, raw), timeout=10)
    except TimeoutError:
        return {"ok": False, "error": "这个网页太复杂，没读出来"}
    if len(text) > limit:
        text = text[:limit] + "……"
    return {"ok": True, "url": current, "title": title, "text": text, "site": _site_name(raw, current),
            "image": _cover(raw, current)}


def _cover(raw: str, url: str) -> str:
    """og:image 或公众号的封面图；只要 https 的（小程序里 http 图片显示不出来）。"""
    for pat in (r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', r'var msg_cdn_url\s*=\s*"([^"]+)"',
                r'<meta[^>]+name="twitter:image"[^>]+content="([^"]+)"'):
        m = re.search(pat, raw)
        if m:
            img = urljoin(url, html.unescape(m.group(1)).strip())
            if img.startswith("http://"):
                img = "https://" + img[len("http://"):]
            return img[:1000] if img.startswith("https://") else ""
    return ""


def _site_name(raw: str, url: str) -> str:
    """公众号文章取公众号名，其它网页取 og:site_name，都没有就用域名。"""
    for pat in (r'var nickname\s*=\s*(?:htmlDecode\()?"([^"]+)"', r'class="profile_nickname"[^>]*>([^<]+)<',
                r'<meta[^>]+property="og:site_name"[^>]+content="([^"]*)"'):
        m = re.search(pat, raw)
        if m and m.group(1).strip():
            return html.unescape(m.group(1)).strip()[:100]
    host = urlparse(url).hostname or ""
    return host.removeprefix("www.")[:100]


def _strip_blocks(body: str, tag: str) -> str:
    """去掉 <tag ...>…</tag> 整块。用 find 线性往后扫：正则的 .*? 遇到大量没闭合的标签会退化成平方复杂度，
    而且正则执行期间不释放解释器锁，放线程里也照样卡住整个进程。没闭合的块连同后面的内容一起丢掉。"""
    low = body.lower()
    open_t, close_t = "<" + tag, "</" + tag
    out, i = [], 0
    while True:
        j = low.find(open_t, i)
        if j < 0:
            out.append(body[i:])
            break
        nxt = low[j + len(open_t): j + len(open_t) + 1]
        if nxt and (nxt.isalnum() or nxt in "-_:"):
            out.append(body[i:j + len(open_t)])  # <scripts、<svg-icon 这类不是要去掉的标签
            i = j + len(open_t)
            continue
        out.append(body[i:j])
        out.append(" ")
        k = low.find(close_t, j)
        if k < 0:
            break
        e = low.find(">", k)
        i = len(body) if e < 0 else e + 1
    return "".join(out)


def _title_of(raw: str) -> str:
    head = raw[:200_000]  # 标题都在开头；只在这一段里找，避免长页面上的回溯
    m = re.search(r'<meta[^>]{0,500}property="og:title"[^>]{0,500}content="([^"]*)"', head)
    if m:
        return html.unescape(m.group(1)).strip()
    low = head.lower()
    a = low.find("<title")
    if a < 0:
        return ""
    b = low.find(">", a)
    c = low.find("</title", b + 1) if b >= 0 else -1
    return html.unescape(head[b + 1:c]).strip()[:200] if c > b >= 0 else ""


def _html_to_text(raw: str) -> tuple[str, str]:
    title = _title_of(raw)
    # 公众号文章正文在 #js_content 里
    body = raw
    m = re.search(r'id="js_content"[^>]*>(.*?)</div>\s*<script', raw, re.S)
    if m:
        body = m.group(1)
    for tag in ("script", "style", "noscript", "svg", "head"):
        body = _strip_blocks(body, tag)
    body = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section)>", "\n", body)
    body = re.sub(r"<[^>]+>", " ", body)
    body = html.unescape(body)
    body = re.sub(r"[ \t　\xa0]+", " ", body)
    body = re.sub(r"\n\s*\n+", "\n", body)
    return title, body.strip()
