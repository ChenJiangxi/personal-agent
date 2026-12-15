from datetime import timedelta
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import media, voice
from ..config import get_settings
from ..models import Attachment, User
from ..schemas import attachment_out
from ..services import safety
from ..timeutil import utcnow
from .deps import current_user, get_session

router = APIRouter()
log = logging.getLogger(__name__)

# 能直接在页面里显示的图片；其余一律当下载文件给（svg、html 之类按上传方说的类型内联显示，可能被拿来跑脚本）
INLINE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
SAFE_HEADERS = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"}


async def _check_upload_quota(s: AsyncSession, user: User, size: int) -> None:
    """每人每天上传总量有上限，免得被人刷满磁盘。"""
    since = utcnow() - timedelta(days=1)
    used = await s.scalar(select(func.coalesce(func.sum(Attachment.size), 0)).where(
        Attachment.user_id == user.id, Attachment.created_at >= since)) or 0
    if used + size > get_settings().upload_daily_mb * 1024 * 1024:
        raise HTTPException(429, f"今天上传的文件太多了（每天最多 {get_settings().upload_daily_mb}MB），明天再传")


async def _read_limited(f: UploadFile, limit_mb: int) -> bytes:
    data = await f.read(limit_mb * 1024 * 1024 + 1)
    if len(data) > limit_mb * 1024 * 1024:
        raise HTTPException(413, f"文件太大了，最多 {limit_mb}MB")
    if not data:
        raise HTTPException(400, "文件是空的")
    return data


@router.post("/upload")
async def upload(
    file: UploadFile = File(...), user: User = Depends(current_user), s: AsyncSession = Depends(get_session)
):
    """先存下来；文字提取放到发消息时做，上传本身要快。"""
    data = await _read_limited(file, get_settings().upload_max_mb)
    await _check_upload_quota(s, user, len(data))
    try:
        att = await media.save(s, user.id, file.filename or "文件", data, file.content_type or "", openid=user.mp_openid)
    except media.MediaSafetyError as e:
        raise HTTPException(422, str(e)) from None
    await s.commit()
    return {"attachment": attachment_out(att)}


@router.post("/voice")
async def transcribe(file: UploadFile = File(...), user: User = Depends(current_user),
                     s: AsyncSession = Depends(get_session)):
    from ..services import usage

    if not voice.available():
        raise HTTPException(503, "还没配置语音识别，先打字吧")
    if await usage.over_limit(s, user):
        raise HTTPException(429, "今天用得有点多了，明天再说吧")
    data = await _read_limited(file, 10)
    fmt = Path(file.filename or "voice.mp3").suffix.lstrip(".") or "mp3"
    try:
        text = await voice.transcribe(data, fmt)
    except Exception as e:  # noqa: BLE001
        log.warning("语音识别失败 user=%s fmt=%s bytes=%d: %s", user.id, fmt, len(data), e)
        raise HTTPException(502, "没听清，再说一次？") from None
    await usage.add(s, user, 1)  # 语音识别也算一次调用
    await s.commit()
    if not text:
        raise HTTPException(422, "没听清，再说一次？")
    await safety.enforce_user_text(user, text, scene=2)
    return {"text": text}


@router.get("/files/{public_id}")
async def get_file(
    public_id: str, exp: int = Query(...), sig: str = Query(...), s: AsyncSession = Depends(get_session)
):
    """签名只绑定不可复用的随机 public_id，旧整数 ID 链接在升级后失效。"""
    att = (await s.execute(select(Attachment).where(Attachment.public_id == public_id))).scalar_one_or_none()
    if att is None or not media.check_sig(public_id, exp, sig):
        raise HTTPException(403, "链接无效或已过期")
    if att.sec_status == "risky":
        raise HTTPException(403, "文件未通过内容安全审核")
    if not att.path or not Path(att.path).is_file():
        raise HTTPException(404, "文件已经清理掉了")
    if att.kind == "image" and att.mime in INLINE_MIMES:
        return FileResponse(att.path, media_type=att.mime, headers=SAFE_HEADERS)
    return FileResponse(att.path, media_type="application/octet-stream", filename=att.name or "文件",
                        headers=SAFE_HEADERS)
