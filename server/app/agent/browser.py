"""真浏览器（Playwright 无头 Chromium）：打开要 JS 才显示内容的网页，按步骤点开、输入搜索、翻页，最后截一屏。

只看公开网页。Chromium 的所有连接（网页、图片、脚本、WebSocket、跳转）都走服务端自己起的本地代理：
代理自己解析域名、确认每个地址都是公网，再连到刚确认过的那个 IP。所以「第一次解析成公网、第二次解析成内网」
这种换解析结果的手法也绕不过去。WebRTC（走 UDP、不经过代理）关掉。不登录、不填密码框、不下载文件。
每次用完整个浏览器就关掉，不留 cookie。最多两个同时开，排队不算进时间，开起来以后整次最多 70 秒。

依赖：pip install playwright && playwright install chromium（Linux 还要 playwright install-deps，
并装中文字体如 fonts-noto-cjk，否则截图里中文是方块）。没装就不提供这个工具。
"""

import asyncio
import importlib.util
import ipaddress
import logging
import socket
import time
from urllib.parse import urlparse, urlsplit

from ..config import get_settings
from . import info

log = logging.getLogger(__name__)
_sem = asyncio.Semaphore(2)
MAX_STEPS = 6
TEXT_CAP = 5000
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Version/17.5 Mobile/15E148 Safari/604.1")
_host_ok: dict[str, tuple[bool, float]] = {}


class BrowseError(Exception):
    pass


def available() -> tuple[bool, str]:
    if not get_settings().browser_enabled:
        return False, "服务端关了浏览器（BROWSER_ENABLED）"
    if importlib.util.find_spec("playwright") is None:
        return False, "服务端没装浏览器（pip install playwright && playwright install chromium）"
    return True, ""


async def _public(host: str) -> bool:
    hit = _host_ok.get(host)
    if hit and time.time() - hit[1] < 300:
        return hit[0]
    ok = await asyncio.to_thread(info._public_host, host)
    _host_ok[host] = (ok, time.time())
    return ok


# ---------- 过滤代理 ----------

PROXY_PORTS = {80, 443, 8080, 8443}
NO_WEBRTC = """(() => {
  for (const k of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'WebTransport']) {
    try { Object.defineProperty(window, k, { value: undefined, configurable: false }); } catch (e) {}
  }
})();"""


def _ip_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast
                or a.is_unspecified)


async def _resolve_public(host: str) -> str | None:
    """解析域名，所有地址都是公网才返回其中一个（之后就连这个 IP，不再解析第二次）。"""
    host = host.strip("[]")
    try:
        ipaddress.ip_address(host)
        return host if _ip_public(host) else None
    except ValueError:
        pass
    try:
        infos = await asyncio.wait_for(asyncio.to_thread(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM), 8)
    except (OSError, TimeoutError):
        return None
    ips = [i[4][0] for i in infos]
    if not ips or not all(_ip_public(ip) for ip in ips):
        return None
    return ips[0]


async def _pipe(r, w) -> None:
    try:
        while True:
            data = await r.read(65536)
            if not data:
                break
            w.write(data)
            await w.drain()
    except (OSError, asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        try:
            w.close()
        except Exception:  # noqa: BLE001
            pass


async def _proxy_conn(reader, writer) -> None:
    upstream = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        line = head.split(b"\r\n", 1)[0].decode("latin-1")
        method, target, ver = line.split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, port = target.rpartition(":")
            port = int(port or 443)
        else:
            u = urlsplit(target)
            if u.scheme != "http" or not u.hostname:
                raise ValueError("bad target")
            host, port = u.hostname, u.port or 80
        ip = await _resolve_public(host) if port in PROXY_PORTS else None
        if ip is None:
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return
        r2, w2 = await asyncio.wait_for(asyncio.open_connection(ip, port), 10)
        upstream = w2
        if method.upper() == "CONNECT":
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
        else:
            # 改成普通请求行；一个连接只转一个请求（Connection: close），下一个请求重新走一遍检查
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            lines = head.decode("latin-1").split("\r\n")[1:]
            keep = [h for h in lines if h and not h.lower().startswith(("proxy-", "connection:", "keep-alive:"))]
            w2.write((f"{method} {path} {ver}\r\n" + "\r\n".join(keep + ["Connection: close"]) + "\r\n\r\n")
                     .encode("latin-1"))
            await w2.drain()
        await asyncio.gather(_pipe(reader, w2), _pipe(r2, writer))
    except (OSError, ValueError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        for w in (writer, upstream):
            if w is not None:
                try:
                    w.close()
                except Exception:  # noqa: BLE001
                    pass


def _site(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


async def browse(url: str, steps: list[dict] | None = None, tz: str = "Asia/Shanghai") -> dict:
    """返回 {url, title, site, text, links, steps, screenshot(bytes|None)}；打不开抛 BrowseError。"""
    u = urlparse((url or "").strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise BrowseError("只能打开 http/https 网页")
    if not await _public(u.hostname):
        raise BrowseError("这个地址不能访问")
    if importlib.util.find_spec("playwright") is None:
        raise BrowseError("服务端没装浏览器")

    try:
        await asyncio.wait_for(_sem.acquire(), 60)
    except TimeoutError:
        raise BrowseError("同时在看的网页太多，过一会儿再试") from None
    proxy = await asyncio.start_server(_proxy_conn, "127.0.0.1", 0)
    try:
        port = proxy.sockets[0].getsockname()[1]
        return await asyncio.wait_for(_browse(url, steps, tz, port), 70)
    except TimeoutError:
        raise BrowseError("网页太慢，70 秒没看完") from None
    finally:
        proxy.close()
        _sem.release()


async def _browse(url: str, steps: list[dict] | None, tz: str, port: int) -> dict:
    from playwright.async_api import Error as PwError
    from playwright.async_api import TimeoutError as PwTimeout
    from playwright.async_api import async_playwright

    hops: list[str] = []
    done: list[str] = [f"打开 {_site(url)}"]
    async with async_playwright() as p:
        try:
            b = await p.chromium.launch(
                headless=True,
                proxy={"server": f"http://127.0.0.1:{port}", "bypass": "<-loopback>"},
                args=["--disable-dev-shm-usage", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                      "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-quic"])
        except PwError as e:
            log.warning("浏览器起不来：%s", str(e)[:200])
            raise BrowseError("服务端浏览器没装好（playwright install chromium）") from None
        try:
            ctx = await b.new_context(
                viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                user_agent=UA, locale="zh-CN", timezone_id=tz, accept_downloads=False, service_workers="block",
                java_script_enabled=True,
            )

            async def guard(route):
                req = route.request
                host = urlparse(req.url).hostname or ""
                if req.url.startswith(("data:", "blob:", "about:")):
                    await route.continue_()
                    return
                if not req.url.startswith(("http://", "https://")) or not host or not await _public(host):
                    await route.abort("blockedbyclient")
                    return
                if req.resource_type == "media":
                    await route.abort("blockedbyclient")
                    return
                await route.continue_()

            await ctx.route("**/*", guard)
            await ctx.add_init_script(NO_WEBRTC)

            def on_request(req):
                # 浏览器自己跟的跳转不经过 route，这里记下来，最后逐个查：跳去过内网的，整次结果作废
                if req.redirected_from is not None:
                    hops.append(req.url)

            ctx.on("request", on_request)
            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            except PwTimeout:
                pass  # 慢的页面先看已经出来的部分
            except PwError as e:
                raise BrowseError(f"打不开：{_pw_reason(e)}") from None
            await _settle(page)
            for st in (steps or [])[:MAX_STEPS]:
                page = await _do(ctx, page, st, done)
            for hop in hops:
                host = urlparse(hop).hostname or ""
                if not hop.startswith(("http://", "https://")) or _looks_internal(host) or not await _public(host):
                    raise BrowseError("页面跳去了不能访问的地址，这次的内容不用了")
            title = (await page.title() or "")[:120]
            final = page.url
            text = await page.evaluate(
                "() => (document.body ? document.body.innerText : '').replace(/\\n{3,}/g, '\\n\\n').trim()")
            links = await page.evaluate("""() => Array.from(document.querySelectorAll('a[href]'))
                .filter(a => a.offsetParent !== null && a.innerText.trim())
                .slice(0, 40).map(a => [a.innerText.trim().slice(0, 40), a.href])""")
            shot = None
            try:
                shot = await page.screenshot(type="jpeg", quality=70, full_page=False, timeout=8000)
            except PwError:
                shot = None
        finally:
            await b.close()
    text = text or ""
    if len(text) > TEXT_CAP:
        text = text[:TEXT_CAP] + "……（后面还有）"
    seen, link_out = set(), []
    for t, href in links or []:
        if href.startswith("http") and href not in seen:
            seen.add(href)
            link_out.append({"text": t, "url": href[:300]})
        if len(link_out) >= 20:
            break
    return {"url": final, "title": title, "site": _site(final), "text": text, "links": link_out, "steps": done,
            "screenshot": shot}


def _looks_internal(host: str) -> bool:
    import ipaddress

    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host in ("localhost",) or host.endswith((".local", ".internal", ".localhost"))
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast


def _pw_reason(e) -> str:
    msg = str(e)
    for key, text in (("ERR_NAME_NOT_RESOLVED", "找不到这个网站"), ("ERR_CONNECTION", "连不上"),
                      ("ERR_BLOCKED_BY_CLIENT", "地址不能访问"), ("ERR_CERT", "证书有问题"),
                      ("ERR_ABORTED", "页面没打开（可能是下载链接）")):
        if key in msg:
            return text
    return "网页出错"


async def _settle(page) -> None:
    from playwright.async_api import Error as PwError

    try:
        await page.wait_for_load_state("networkidle", timeout=5000)
    except PwError:
        pass
    await page.wait_for_timeout(500)


async def _do(ctx, page, st: dict, done: list[str]):
    """执行一步；做不到的记下来接着往下，不整个失败。返回之后要用的页面（点开新标签页时换过去）。"""
    from playwright.async_api import Error as PwError

    if not isinstance(st, dict):
        return page
    act = (st.get("do") or "").strip()
    text = str(st.get("text") or "").strip()[:80]
    sel = str(st.get("selector") or "").strip()[:200]
    before = len(ctx.pages)
    try:
        if act == "click":
            if sel:
                target = page.locator(sel).first
            else:
                target = page.get_by_role("link", name=text).or_(page.get_by_role("button", name=text)) \
                    .or_(page.get_by_text(text)).first
            await target.click(timeout=6000)
            done.append(f"点了「{text or sel}」")
        elif act == "type":
            target = page.locator(sel).first if sel else page.locator(
                "input[type=search], input[type=text], input:not([type]), textarea").first
            kind = (await target.get_attribute("type", timeout=4000) or "").lower()
            if kind == "password":
                done.append("没填密码框（不替你登录）")
                return page
            await target.fill(text, timeout=6000)
            if st.get("submit", True):
                await target.press("Enter")
            done.append(f"输入「{text}」" + ("并搜索" if st.get("submit", True) else ""))
        elif act == "scroll":
            await page.evaluate("() => window.scrollBy(0, Math.round(window.innerHeight * 0.85))")
            done.append("往下翻了一屏")
        elif act == "back":
            await page.go_back(timeout=8000)
            done.append("返回上一页")
        elif act == "wait":
            await page.wait_for_timeout(min(5.0, float(st.get("seconds") or 2)) * 1000)
            done.append("等了一会儿")
        else:
            return page
    except PwError:
        done.append(f"没做成：{act} {text or sel}".strip())
        return page
    if len(ctx.pages) > before:
        page = ctx.pages[-1]
    await _settle(page)
    return page
