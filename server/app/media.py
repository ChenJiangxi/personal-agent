"""用户发来的图片和文件：保存、签名链接、提取文字、过期清理。

提取出的文字存在 Attachment.text 里，拼进对话给模型看；原文件过了保留期删掉。
"""

import asyncio
import hashlib
import hmac
import io
import logging
import re
import secrets
import time
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from .agent import vision
from .config import get_settings
from .models import Attachment, SavedItem
from .timeutil import utcnow

log = logging.getLogger(__name__)

TEXT_LIMIT = 6000
PARSE_TIMEOUT = 30  # 解析一个文件最多多少秒
DOCX_XML_MAX = 30 * 1024 * 1024  # docx 正文解压后最大多少字节
IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}


class MediaSafetyError(Exception):
    pass


def _root() -> Path:
    p = Path(get_settings().upload_dir).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def kind_of(name: str, mime: str) -> str:
    ext = Path(name).suffix.lower()
    return "image" if (mime in IMAGE_MIMES or ext in IMAGE_EXTS) else "file"


async def save(
    s: AsyncSession,
    user_id: int,
    name: str,
    data: bytes,
    mime: str,
    kind: str | None = None,
    *,
    openid: str | None = None,
    scene: int = 2,
) -> Attachment:
    kind = kind or kind_of(name, mime)
    if kind == "image":
        from .wechat import mp

        verdict = await mp.img_sec_check(data, mime)
        if verdict == "risky":
            raise MediaSafetyError("这张图片没有通过内容安全检查，请换一张")
        if verdict == "unavailable" and not get_settings().mp_img_sec_fail_open:
            raise MediaSafetyError("图片安全检查暂时不可用，请稍后重试")
    ext = Path(name).suffix.lower()[:10] or ""
    folder = _root() / str(user_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{ext}"
    path.write_bytes(data)
    att = Attachment(
        user_id=user_id,
        public_id=secrets.token_urlsafe(24),
        kind=kind,
        name=(name or path.name)[:255],
        mime=mime or "",
        size=len(data),
        path=str(path),
        sec_status="pass",
    )
    s.add(att)
    await s.flush()
    # 同步检查通过后，若已配公网地址与用户 mp_openid，事务提交后再异步调用微信 mediaCheckAsync v2 做深度复核
    # （等 commit 完成再发起请求，避免微信回调下载 /api/files/{public_id} 时查不到未提交的附件记录）
    st = get_settings()
    if kind == "image" and st.mp_img_sec_check and st.mp_media_check_async and st.public_base_url:
        mp_oid = openid
        if not mp_oid:
            from .models import User

            u = await s.get(User, user_id)
            mp_oid = u.mp_openid if u is not None else None
        if mp_oid:
            att.sec_status = "pending"
            att_id = att.id

            def _after_commit(_session, _att_id=att_id, _oid=mp_oid, _scene=scene):
                from .locks import spawn

                spawn(submit_media_check(_att_id, _oid, scene=_scene), name=f"media-check:{_att_id}")

            event.listen(s.sync_session, "after_commit", _after_commit, once=True)
    return att


async def submit_media_check(att_id: int, openid: str | None = None, *, scene: int = 2) -> str | None:
    """在附件事务已提交后调用微信 mediaCheckAsync v2，并把返回的 trace_id 写回数据库。"""
    from . import db
    from .models import User
    from .wechat import mp

    st = get_settings()
    if not (st.mp_img_sec_check and st.mp_media_check_async and st.public_base_url):
        return None
    async with db.session() as s:
        att = await s.get(Attachment, att_id)
        if att is None or att.kind != "image" or not att.path or att.sec_status == "risky":
            return None
        mp_oid = openid
        if not mp_oid:
            u = await s.get(User, att.user_id)
            mp_oid = u.mp_openid if u is not None else None
        if not mp_oid:
            return None
        url = signed_url(att, ttl=3600)
        if not url:
            return None
        trace_id = await mp.media_check_async(mp_oid, url, media_type=2, scene=scene)
        if trace_id:
            att.sec_trace_id = trace_id
            att.sec_status = "pending"
        elif att.sec_status == "pending":
            att.sec_status = "pass"
        await s.commit()
        return trace_id


async def handle_media_check_result(s: AsyncSession, msg: dict) -> bool:
    """处理微信 /wechat/mp 异步推送的 wxa_media_check 审核结果。"""
    trace_id = str(msg.get("trace_id") or msg.get("TraceId") or "").strip()
    if not trace_id:
        log.warning("wxa_media_check 缺少 trace_id")
        return True
    att = (await s.execute(select(Attachment).where(Attachment.sec_trace_id == trace_id))).scalar_one_or_none()
    if att is None:
        # 极端情况下回调到达比 trace_id 落库早半拍，短暂重查一次
        await asyncio.sleep(0.5)
        att = (await s.execute(select(Attachment).where(Attachment.sec_trace_id == trace_id))).scalar_one_or_none()
    if att is None:
        log.info("wxa_media_check 未找到对应附件 trace_id=%s", trace_id)
        return True
    errcode = int(msg.get("errcode", 0) or 0)
    result = msg.get("result")
    suggest = ""
    label = None
    if isinstance(result, dict):
        suggest = str(result.get("suggest") or "").lower()
        label = result.get("label")
    else:
        suggest = str(msg.get("suggest") or "").lower()
        label = msg.get("label")

    st = get_settings()
    if errcode != 0:
        log.warning("wxa_media_check 异步审核返回错误 trace_id=%s errcode=%s errmsg=%s", trace_id, errcode, msg.get("errmsg", ""))
        return True
    if suggest == "pass":
        att.sec_status = "pass"
        await s.commit()
        return True
    if suggest == "risky" or (suggest == "review" and st.mp_sec_block_review):
        log.warning("wxa_media_check 异步拦截附件 att_id=%s user_id=%s suggest=%s label=%s", att.id, att.user_id, suggest, label)
        att.sec_status = "risky"
        if att.path:
            try:
                Path(att.path).unlink(missing_ok=True)
            except OSError:
                pass
            att.path = None
        att.text = "（图片未通过内容安全审核，已屏蔽）"
        # 若该图已存进收藏，一并屏蔽收藏摘要和正文
        saved_rows = (await s.execute(select(SavedItem).where(SavedItem.attachment_id == att.id))).scalars().all()
        for item in saved_rows:
            item.summary = "（内容未通过内容安全审核，已屏蔽）"
            item.content = ""
        await s.commit()
        return True
    att.sec_status = "pass"
    await s.commit()
    return True


def read_bytes(att: Attachment) -> bytes | None:
    if not att.path:
        return None
    p = Path(att.path)
    return p.read_bytes() if p.is_file() else None


# ---------- 签名链接：<image src> 带不了登录头，用有时效的签名代替 ----------

def _sig(public_id: str, exp: int) -> str:
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, f"file:{public_id}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def signed_url(att: Attachment, ttl: int = 3600) -> str | None:
    if not att.path or att.sec_status == "risky":
        return None
    exp = int(time.time()) + ttl
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/api/files/{att.public_id}?exp={exp}&sig={_sig(att.public_id, exp)}"


_ATT_KEYS = ("attachment", "screenshot")
_ATT_LISTS = ("images", "files")


def strip_urls(actions: list[dict]) -> list[dict]:
    """要长期存的 action（自动化运行记录）里去掉签名链接，只留附件 id；给前端时再用 resign 签新的。"""
    def strip(att):
        return {k: v for k, v in att.items() if k != "url"} if isinstance(att, dict) else att

    out = []
    for a in actions or []:
        a = dict(a)
        for k in _ATT_KEYS:
            if isinstance(a.get(k), dict):
                a[k] = strip(a[k])
        for k in _ATT_LISTS:
            if isinstance(a.get(k), list):
                a[k] = [strip(x) for x in a[k]]
        out.append(a)
    return out


def _att_ids(actions: list[dict]) -> set[int]:
    ids: set[int] = set()
    for a in actions or []:
        for k in _ATT_KEYS:
            if isinstance(a.get(k), dict) and a[k].get("id"):
                ids.add(a[k]["id"])
        for k in _ATT_LISTS:
            for x in a.get(k) or []:
                if isinstance(x, dict) and x.get("id"):
                    ids.add(x["id"])
        run = a.get("run")
        if isinstance(run, dict):
            ids |= _att_ids(run.get("actions") or [])
    return ids


async def resign(s: AsyncSession, user_id: int, actions: list[dict]) -> list[dict]:
    """给 action 里的附件（含自动化运行记录里嵌套的）换上新的签名链接。别人的附件不签。"""
    from sqlalchemy import select

    ids = _att_ids(actions)
    if not ids:
        return actions
    from ..schemas import attachment_out

    found = {a.id: attachment_out(a) for a in (await s.execute(
        select(Attachment).where(Attachment.id.in_(ids), Attachment.user_id == user_id))).scalars()}

    def fix(a: dict) -> dict:
        a = dict(a)
        for k in _ATT_KEYS:
            if isinstance(a.get(k), dict):
                a[k] = found.get(a[k].get("id"), a[k])
        for k in _ATT_LISTS:
            if isinstance(a.get(k), list):
                a[k] = [found.get(x.get("id"), x) if isinstance(x, dict) else x for x in a[k]]
        if isinstance(a.get("run"), dict):
            a["run"] = {**a["run"], "actions": [fix(x) for x in a["run"].get("actions") or []]}
        return a

    return [fix(a) for a in actions]


def check_sig(public_id: str, exp: int, sig: str) -> bool:
    return exp >= time.time() and hmac.compare_digest(_sig(public_id, exp), sig or "")


# ---------- 提取文字 ----------

async def extract(att: Attachment) -> str:
    """返回给模型看的内容；失败时返回一句说明，不抛错。"""
    data = read_bytes(att)
    if data is None:
        return ""
    ext = Path(att.name).suffix.lower()
    try:
        if att.kind == "image":
            text = await vision.describe(data, att.mime or "image/jpeg")
        elif ext == ".pdf" or att.mime == "application/pdf":
            # 解析放线程里并限时：PDF 解析是纯 CPU 活，放在事件循环里会卡住提醒和所有聊天流
            text = await asyncio.wait_for(asyncio.to_thread(_pdf_text, data), timeout=PARSE_TIMEOUT)
        elif ext == ".docx":
            text = await asyncio.wait_for(asyncio.to_thread(_docx_text, data), timeout=PARSE_TIMEOUT)
        elif ext in (".txt", ".md", ".csv", ".json", ".log") or att.mime.startswith("text/"):
            text = data.decode("utf-8", "replace")
        else:
            return f"（{att.name} 这种格式我还读不了）"
    except vision.VisionUnavailable:
        return "（还没配置看图模型，这张图我看不了）"
    except TimeoutError:
        return f"（{att.name} 太复杂，没在时间内读完）"
    except Exception as e:  # noqa: BLE001
        log.warning("提取附件 %s 失败：%s", att.id, e)
        return f"（{att.name} 没读出来）"
    text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
    if len(text) > TEXT_LIMIT:
        text = text[:TEXT_LIMIT] + "\n……（后面省略）"
    return text or f"（{att.name} 里没有可读的文字）"


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages[:30]:
        parts.append(page.extract_text() or "")
        if sum(len(p) for p in parts) > TEXT_LIMIT:
            break
    return "\n".join(parts)


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        # 先看解压后多大：20MB 的 docx 可以解压出几 GB（压缩炸弹），直接读会撑爆进程
        if z.getinfo("word/document.xml").file_size > DOCX_XML_MAX:
            raise ValueError("document.xml 太大")
        with z.open("word/document.xml") as f:
            xml = f.read(DOCX_XML_MAX + 1).decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def describe_for_model(atts: list[Attachment]) -> str:
    """拼进用户消息里的附件说明。"""
    lines = []
    for a in atts:
        label = "图片" if a.kind == "image" else "文件"
        lines.append(f"[用户发来{label}「{a.name}」（附件 a{a.id}），内容如下]\n{a.text or '（空）'}")
    return "\n\n".join(lines)


# ---------- 清理 ----------

async def cleanup(s: AsyncSession) -> int:
    """删掉超过保留期的原文件，返回删掉的个数。"""
    cutoff = utcnow() - timedelta(days=get_settings().upload_retention_days)
    rows = (
        await s.execute(
            select(Attachment).where(
                Attachment.created_at < cutoff, Attachment.path.is_not(None),
                # 收藏里的图片和文件一直留着
                Attachment.id.not_in(select(SavedItem.attachment_id).where(SavedItem.attachment_id.is_not(None))),
            ).limit(500)
        )
    ).scalars().all()
    n = 0
    for a in rows:
        try:
            Path(a.path).unlink(missing_ok=True)
            n += 1
        except OSError as e:
            log.warning("删除过期附件 %s 失败：%s", a.id, e)
            continue
        a.path = None
    await s.commit()
    return n
