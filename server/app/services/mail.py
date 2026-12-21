"""邮箱：用授权码通过 IMAP 读、SMTP 发。

- 授权码用 Fernet（对称加密）加密后入库，密钥取 DATA_KEY，没配就从 JWT_SECRET 派生。
- 邮件正文不入库：只在用户问到、或每天整理时现读。
- imaplib / smtplib 是同步库，放到线程里跑；每次操作开一个连接、用完就关。
"""

import asyncio
import base64
import email
import hashlib
import imaplib
import logging
import re
import smtplib
import ssl
from datetime import datetime, timedelta
from types import SimpleNamespace
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid, parseaddr, parsedate_to_datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import MailAccount, User
from ..timeutil import UTC, iso_local

log = logging.getLogger(__name__)

PROVIDERS = [
    {"id": "qq", "name": "QQ 邮箱", "domains": ["qq.com", "foxmail.com", "vip.qq.com"],
     "imap": ("imap.qq.com", 993), "smtp": ("smtp.qq.com", 465),
     "help": "QQ 邮箱网页版 → 设置 → 账号 → 开启「IMAP/SMTP 服务」，按提示发短信后会给你一串授权码"},
    {"id": "163", "name": "网易 163 邮箱", "domains": ["163.com"], "imap": ("imap.163.com", 993),
     "smtp": ("smtp.163.com", 465), "help": "163 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码"},
    {"id": "126", "name": "网易 126 邮箱", "domains": ["126.com"], "imap": ("imap.126.com", 993),
     "smtp": ("smtp.126.com", 465), "help": "126 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码"},
    {"id": "yeah", "name": "网易 yeah.net", "domains": ["yeah.net"], "imap": ("imap.yeah.net", 993),
     "smtp": ("smtp.yeah.net", 465), "help": "网页版 → 设置 → POP3/SMTP/IMAP → 开启 IMAP/SMTP 服务，新增授权密码"},
    {"id": "exmail", "name": "企业微信邮箱", "domains": [], "imap": ("imap.exmail.qq.com", 993),
     "smtp": ("smtp.exmail.qq.com", 465), "help": "企业微信邮箱网页版 → 设置 → 客户端设置 → 开启 IMAP/SMTP，生成客户端专用密码"},
    {"id": "aliyun", "name": "阿里邮箱", "domains": ["aliyun.com"], "imap": ("imap.aliyun.com", 993),
     "smtp": ("smtp.aliyun.com", 465), "help": "阿里邮箱网页版 → 设置 → 账户 → 开启 IMAP/SMTP，设置客户端密码"},
]
_NETEASE = ("imap.163.com", "imap.126.com", "imap.yeah.net")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class MailError(Exception):
    """给用户看的错误。"""


class MailAuthError(MailError):
    """连不上或登录不了：账号本身出了问题，要在资料页标成「连不上」。"""


# ---------- 加密 ----------

def _fernet():
    from cryptography.fernet import Fernet

    st = get_settings()
    key = st.data_key or base64.urlsafe_b64encode(hashlib.sha256(("mail:" + st.jwt_secret).encode()).digest()).decode()
    return Fernet(key.encode())


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


# ---------- 账号 ----------

def provider_for(address: str) -> dict | None:
    domain = address.rsplit("@", 1)[-1].lower()
    return next((p for p in PROVIDERS if domain in p["domains"]), None)


def provider_name(acc: MailAccount) -> str:
    p = next((p for p in PROVIDERS if p["id"] == acc.provider), None)
    return p["name"] if p else acc.address.rsplit("@", 1)[-1]


def account_out(acc: MailAccount | None, tz: str) -> dict | None:
    if acc is None:
        return None
    return {"address": acc.address, "provider": provider_name(acc), "status": acc.status, "last_error": acc.last_error,
            "last_checked_at": iso_local(acc.last_checked_at, tz), "digest": acc.digest, "digest_time": acc.digest_time,
            "can_send": acc.can_send}


def providers_out() -> list[dict]:
    return [{"id": p["id"], "name": p["name"], "domains": p["domains"], "help": p["help"]} for p in PROVIDERS]


async def get_account(s: AsyncSession, user: User) -> MailAccount | None:
    return (await s.execute(select(MailAccount).where(MailAccount.user_id == user.id))).scalar_one_or_none()


async def require(s: AsyncSession, user: User) -> MailAccount:
    acc = await get_account(s, user)
    if acc is None:
        raise MailError("还没连邮箱。在小程序「我的 → 邮箱」里用授权码连上就行")
    return acc


async def connect(s: AsyncSession, user: User, address: str, secret: str, *, imap_host: str = "", imap_port: int = 0,
                  smtp_host: str = "", smtp_port: int = 0, provider_id: str = "") -> MailAccount:
    address, secret = (address or "").strip(), (secret or "").strip().replace(" ", "")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address):
        raise MailError("邮箱地址不对")
    if not secret:
        raise MailError("要填授权码")
    prov = next((p for p in PROVIDERS if p["id"] == provider_id), None) or provider_for(address)
    ih = imap_host.strip() or (prov["imap"][0] if prov else "")
    sh = smtp_host.strip() or (prov["smtp"][0] if prov else "")
    if not ih or not sh:
        raise MailError("这个邮箱要填收信（IMAP）和发信（SMTP）服务器")
    from ..agent.info import _public_host

    ports = {"imap": int(imap_port or (prov["imap"][1] if prov else 993)),
             "smtp": int(smtp_port or (prov["smtp"][1] if prov else 465))}
    if ports["imap"] not in (993,) or ports["smtp"] not in (465, 587):
        raise MailError("只支持加密连接：收信 993 端口，发信 465 或 587 端口")
    for host in (ih, sh):
        if not await asyncio.to_thread(_public_host, host):
            raise MailError(f"服务器地址不能用：{host}")
    if not secret.isascii():
        raise MailError("授权码只会是字母和数字，检查一下有没有输错")
    acc = await get_account(s, user) or MailAccount(user_id=user.id)
    changed = bool(acc.id and (address[:200] != acc.address or ih[:100] != acc.imap_host))
    acc.address, acc.provider = address[:200], prov["id"] if prov else ""
    acc.imap_host, acc.imap_port = ih[:100], ports["imap"]
    acc.smtp_host, acc.smtp_port = sh[:100], ports["smtp"]
    acc.secret_enc = encrypt(secret)
    await asyncio.to_thread(_login_test, _snap(acc), secret)
    if changed:
        acc.last_seen_uid = 0
        acc.auto_seen_uid = 0
        acc.last_digest_on = None
        acc.auto_checked_at = None
    acc.status, acc.last_error, acc.last_checked_at = "ok", "", datetime.now(UTC).replace(tzinfo=None)
    s.add(acc)
    await s.flush()
    return acc


# ---------- IMAP（同步，在线程里跑） ----------

def _open(acc: MailAccount, secret: str) -> imaplib.IMAP4_SSL:
    try:
        conn = imaplib.IMAP4_SSL(acc.imap_host, acc.imap_port, ssl_context=ssl.create_default_context(), timeout=20)
    except Exception as e:  # noqa: BLE001  超时、DNS、证书都算连不上
        raise MailAuthError(f"连不上收信服务器 {acc.imap_host}") from e
    try:
        conn.login(acc.address, secret)
    except Exception as e:  # noqa: BLE001
        try:
            conn.shutdown()
        except Exception:  # noqa: BLE001
            pass
        if isinstance(e, imaplib.IMAP4.error):
            raise MailAuthError("登录失败：授权码不对，或者邮箱里还没开启 IMAP 服务") from e
        raise MailAuthError("登录收信服务器超时，稍后再试") from e
    if acc.imap_host in _NETEASE:
        # 网易邮箱要求客户端先报身份，否则 SELECT 会报 Unsafe Login
        imaplib.Commands["ID"] = ("AUTH", "SELECTED")
        try:
            conn._simple_command("ID", '("name" "personal-agent" "version" "1.0" "vendor" "personal-agent")')
        except imaplib.IMAP4.error:
            pass
    typ, _ = conn.select("INBOX", readonly=True)
    if typ != "OK":
        raise MailError("打不开收件箱")
    return conn


def _close(conn) -> None:
    try:
        conn.logout()
    except Exception:  # noqa: BLE001
        pass


def _login_test(acc: MailAccount, secret: str) -> None:
    _close(_open(acc, secret))


def _dec(value) -> str:
    """解码邮件头，并把折行合成一行（带换行的头部再写进新邮件会报错）。"""
    if not value:
        return ""
    try:
        text = str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001
        text = str(value)
    return " ".join(text.split())


def _body_text(msg) -> tuple[str, list[str]]:
    from ..agent.info import _html_to_text

    plain, html_part, files = "", "", []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart":
            continue
        name = part.get_filename()
        if name or (part.get("Content-Disposition") or "").lower().startswith("attachment"):
            files.append(_dec(name) or "附件")
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, AssertionError):
            continue
        if part.get_content_type() == "text/plain" and not plain:
            plain = text
        elif part.get_content_type() == "text/html" and not html_part:
            html_part = text
    if not plain and html_part:
        plain = _html_to_text(html_part)[1]
    plain = re.sub(r"\n\s*\n+", "\n", plain.replace("\r", "")).strip()
    return plain, files


def _summary(uid: str, msg, flags: bytes = b"", body: str | None = None) -> dict:
    name, addr = parseaddr(_dec(msg.get("From")))
    try:
        when = parsedate_to_datetime(msg.get("Date")).astimezone(UTC).replace(tzinfo=None)
    except (TypeError, ValueError):
        when = None
    out = {"uid": uid, "from": name or addr, "from_addr": addr, "subject": _dec(msg.get("Subject")) or "（无主题）",
           "date": when, "unread": b"\\Seen" not in flags, "snippet": ""}
    if body is not None:
        out["snippet"] = re.sub(r"\s+", " ", body)[:120]
    return out


def _since(days: int) -> str:
    d = datetime.now(UTC) - timedelta(days=days)
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def _headers(conn, uids: list[bytes]) -> list[dict]:
    if not uids:
        return []
    typ, data = conn.uid("FETCH", b",".join(uids), "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
    out = []
    data = data or []
    for i, item in enumerate(data):
        if not isinstance(item, tuple):
            continue
        meta, raw = item
        # 有的服务器把 UID、FLAGS 放在头部内容之后、紧跟着的那段里
        tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        m = re.search(rb"UID (\d+)", meta) or re.search(rb"UID (\d+)", tail)
        flags = re.search(rb"FLAGS \(([^)]*)\)", meta) or re.search(rb"FLAGS \(([^)]*)\)", tail)
        if m:
            out.append(_summary(m.group(1).decode(), email.message_from_bytes(raw), flags.group(1) if flags else b""))
    return out


def _fetch(conn, uid: str, limit: int = 400_000):
    if not str(uid).isdigit():
        raise MailError("邮件编号不对")
    typ, data = conn.uid("FETCH", str(uid).encode(), f"(BODY.PEEK[]<0.{limit}>)")
    raw = next((it[1] for it in data or [] if isinstance(it, tuple)), None)
    if not raw:
        raise MailError("找不到这封邮件，可能已经被删了")
    return email.message_from_bytes(raw)


def _max_uid_sync(acc: MailAccount, secret: str) -> int:
    """返回收件箱当前最大 UID；整个收件箱为空时返回 -1（供自动化首次初始化水位，避免误扫历史旧信）。"""
    conn = _open(acc, secret)
    try:
        typ, data = conn.uid("SEARCH", None, "UID", "*")
        raw = (data[0] or b"").split() if typ == "OK" and data else []
        uids = [int(u) for u in raw if u.isdigit()]
        return max(uids) if uids else -1
    finally:
        _close(conn)


def _search_sync(acc: MailAccount, secret: str, words: list[str], sender: str, days: int, unread_only: bool,
                 limit: int) -> list[dict]:
    conn = _open(acc, secret)
    try:
        typ, data = conn.uid("SEARCH", None, "SINCE", _since(days))
        uids = (data[0] or b"").split()[-300:] if typ == "OK" and data else []
        heads = _headers(conn, uids)
        heads.sort(key=lambda h: h["date"] or datetime.min, reverse=True)

        def hit(h):
            hay = f"{h['subject']} {h['from']} {h['from_addr']}".lower()
            if sender and sender.lower() not in f"{h['from']} {h['from_addr']}".lower():
                return False
            if unread_only and not h["unread"]:
                return False
            return all(w.lower() in hay for w in words) if words else True

        found = [h for h in heads if hit(h)][:limit]
        # 前几封补一行摘要
        for h in found[:8]:
            try:
                h["snippet"] = re.sub(r"\s+", " ", _body_text(_fetch(conn, h["uid"], 60_000))[0])[:120]
            except MailError:
                pass
        return found
    finally:
        _close(conn)


def _new_since_sync(acc: MailAccount, secret: str, after_uid: int, limit: int) -> list[dict]:
    """自动化用：UID 比 after_uid 大的邮件，按 UID 从旧到新取前 limit 封。
    不按日期取最新的若干封，否则一轮来信太多时较早的那些永远看不到。"""
    conn = _open(acc, secret)
    try:
        typ, data = conn.uid("SEARCH", None, "UID", f"{max(after_uid, 0) + 1}:*")
        raw = (data[0] or b"").split() if typ == "OK" and data else []
        # 「N:*」在没有新信时也会返回现有最大的 UID，要再按大小过滤一遍
        uids = sorted((u for u in raw if u.isdigit() and int(u) > after_uid), key=int)[:limit]
        heads = _headers(conn, uids)
        heads.sort(key=lambda h: int(h["uid"]))
        for h in heads:
            try:
                h["snippet"] = re.sub(r"\s+", " ", _body_text(_fetch(conn, h["uid"], 60_000))[0])[:120]
            except MailError:
                pass
        return heads
    finally:
        _close(conn)


def _read_sync(acc: MailAccount, secret: str, uid: str) -> dict:
    conn = _open(acc, secret)
    try:
        msg = _fetch(conn, uid)
    finally:
        _close(conn)
    body, files = _body_text(msg)
    out = _summary(uid, msg, b"\\Seen", body)
    out.update(to=", ".join(a for _, a in getaddresses([_dec(msg.get("To"))])), text=body[:8000],
               attachments=files, message_id=" ".join(str(msg.get("Message-ID") or "").split()),
               references=" ".join(str(msg.get("References") or "").split()))
    return out


ATTACH_MAX = 20 * 1024 * 1024


def _attachment_sync(acc: MailAccount, secret: str, uid: str, index: int) -> tuple[str, bytes, str]:
    """第 index 个附件（从 0 数，顺序和 email_read 列出的一致）→ (文件名, 内容, 类型)。"""
    if not str(uid).isdigit():
        raise MailError("邮件编号不对")
    limit = int(ATTACH_MAX * 1.4) + 1_000_000  # 附件在邮件里是 base64，原文比文件大三分之一多
    conn = _open(acc, secret)
    try:
        typ, data = conn.uid("FETCH", uid.encode(), f"(BODY.PEEK[]<0.{limit}>)")
    finally:
        _close(conn)
    raw = next((it[1] for it in data or [] if isinstance(it, tuple)), None)
    if not raw:
        raise MailError("找不到这封邮件，可能已经被删了")
    if len(raw) >= limit:  # 读满了说明后面还有：附件不完整，不能存
        raise MailError("这封邮件太大了（附件超过 20 MB），在电脑上下载吧")
    msg = email.message_from_bytes(raw)
    n = 0
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart":
            continue
        name = part.get_filename()
        if name or (part.get("Content-Disposition") or "").lower().startswith("attachment"):
            if n == index:
                data = part.get_payload(decode=True) or b""
                if len(data) > ATTACH_MAX:
                    raise MailError("附件太大了（超过 20 MB）")
                return _dec(name) or "附件", data, part.get_content_type() or ""
            n += 1
    raise MailError("找不到这个附件")


async def attachment(s: AsyncSession, user: User, uid: str, index: int) -> tuple[str, bytes, str]:
    acc = await require(s, user)
    return await _run(s, acc, _attachment_sync, str(uid), int(index))


def _send_sync(acc: MailAccount, secret: str, to: list[str], subject: str, body: str, reply: dict | None) -> None:
    msg = EmailMessage()
    msg["From"] = formataddr(("", acc.address))
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=acc.address.rsplit("@", 1)[-1])
    if reply and reply.get("message_id"):
        msg["In-Reply-To"] = reply["message_id"]
        msg["References"] = (reply.get("references", "") + " " + reply["message_id"]).strip()
    msg.set_content(body)
    try:
        if acc.smtp_port == 587:
            with smtplib.SMTP(acc.smtp_host, 587, timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                smtp.login(acc.address, secret)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP_SSL(acc.smtp_host, acc.smtp_port, context=ssl.create_default_context(), timeout=20) as smtp:
                smtp.login(acc.address, secret)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise MailAuthError("发信登录失败：授权码不对，或者邮箱里还没开启 SMTP 服务") from e
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"发信失败：{e.__class__.__name__}") from e


# ---------- 对外 ----------

def _snap(acc: MailAccount) -> SimpleNamespace:
    """线程里只用普通对象，不碰数据库会话里的 ORM 对象。"""
    return SimpleNamespace(address=acc.address, imap_host=acc.imap_host, imap_port=acc.imap_port,
                           smtp_host=acc.smtp_host, smtp_port=acc.smtp_port)


async def _mark(acc_id: int, status: str, error: str = "") -> None:
    from .. import db

    async with db.session() as s2:
        a = await s2.get(MailAccount, acc_id)
        if a is not None:
            a.status, a.last_error = status, error[:200]
            if status == "ok":
                a.last_checked_at = datetime.now(UTC).replace(tzinfo=None)
            await s2.commit()


async def _run(s: AsyncSession, acc: MailAccount, fn, *args):
    try:
        secret = decrypt(acc.secret_enc)
    except Exception as e:  # noqa: BLE001  换过 DATA_KEY / JWT_SECRET
        await _mark(acc.id, "error", "要重新连一次邮箱")
        raise MailAuthError("邮箱要重新连一次（在「我的 → 邮箱」里）") from e
    try:
        result = await asyncio.to_thread(fn, _snap(acc), secret, *args)
    except MailAuthError as e:
        await _mark(acc.id, "error", str(e))
        raise
    except MailError:
        raise  # 找不到邮件之类，不是账号的问题
    except Exception as e:  # noqa: BLE001
        log.warning("邮箱操作出错 user=%s：%s", acc.user_id, e.__class__.__name__)
        raise MailError("邮箱服务器出错了，稍后再试") from e
    if acc.status != "ok" or acc.last_error:
        await _mark(acc.id, "ok")
    return result


def mail_out(h: dict, tz: str) -> dict:
    return {k: (iso_local(v, tz) if k == "date" else v) for k, v in h.items()
            if k in ("uid", "from", "from_addr", "subject", "date", "snippet", "unread")}


async def search(s: AsyncSession, user: User, query: str = "", sender: str = "", days: int = 14,
                 unread_only: bool = False, limit: int = 10) -> list[dict]:
    acc = await require(s, user)
    words = [w for w in re.split(r"\s+", (query or "").strip()) if w][:4]
    days = max(1, min(90, int(days or 14)))
    found = await _run(s, acc, _search_sync, words, (sender or "").strip(), days, bool(unread_only), limit)
    return [mail_out(h, user.timezone) for h in found]


async def read(s: AsyncSession, user: User, uid: str) -> dict:
    acc = await require(s, user)
    out = await _run(s, acc, _read_sync, str(uid))
    out["date"] = iso_local(out["date"], user.timezone)
    return out


async def send(s: AsyncSession, user: User, to: list[str], subject: str, body: str, reply_uid: str = "") -> None:
    acc = await require(s, user)
    if not acc.can_send:
        raise MailError("邮箱现在是只读的。要我替你发信，先在小程序「我的 → 邮箱」里打开「允许替我发信」")
    to = [a for _, a in getaddresses(to) if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a or "")]
    if not to:
        raise MailError("收件人地址不对")
    if not (subject or "").strip() or not (body or "").strip():
        raise MailError("要有标题和正文")
    reply = await _run(s, acc, _read_sync, str(reply_uid)) if reply_uid else None
    if reply and not subject.lower().startswith("re"):
        subject = "Re: " + reply["subject"]
    await _run(s, acc, _send_sync, to[:10], subject.strip()[:200], body.strip()[:20000], reply)


async def digest_new(s: AsyncSession, user: User, limit: int = 20) -> list[dict]:
    """上次检查之后新到的邮件（不限已读/未读，按 UID 增量拉取，避免在手机点开一眼就漏报）。"""
    acc = await require(s, user)
    if acc.last_seen_uid and acc.last_seen_uid > 0:
        fresh = await _run(s, acc, _new_since_sync, acc.last_seen_uid, limit)
        batch = fresh[:limit]
        if batch:
            acc.last_seen_uid = max(acc.last_seen_uid, max(int(h["uid"]) for h in batch))
        return [mail_out(h, user.timezone) for h in batch]
    # 首次整理还没有 UID 水位：只取最近两天的新邮件并初始化水位
    found = await _run(s, acc, _search_sync, [], "", 2, False, 60)
    if found:
        acc.last_seen_uid = max(int(h["uid"]) for h in found)
    return [mail_out(h, user.timezone) for h in found[:limit]]


unread_new = digest_new
