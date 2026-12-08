from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import media, voice
from ..config import get_settings
from ..models import Attachment, User
from ..schemas import attachment_out
from .deps import current_user, get_session

router = APIRouter()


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
    try:
        att = await media.save(s, user.id, file.filename or "文件", data, file.content_type or "")
    except media.MediaSafetyError as e:
        raise HTTPException(422, str(e)) from None
    await s.commit()
    return {"attachment": attachment_out(att)}


@router.post("/voice")
async def transcribe(file: UploadFile = File(...), user: User = Depends(current_user)):
    if not voice.available():
        raise HTTPException(503, "还没配置语音识别，先打字吧")
    data = await _read_limited(file, 10)
    fmt = Path(file.filename or "voice.mp3").suffix.lstrip(".") or "mp3"
    try:
        text = await voice.transcribe(data, fmt)
    except Exception:  # noqa: BLE001
        raise HTTPException(502, "没听清，再说一次？") from None
    if not text:
        raise HTTPException(422, "没听清，再说一次？")
    return {"text": text}


@router.get("/files/{public_id}")
async def get_file(
    public_id: str, exp: int = Query(...), sig: str = Query(...), s: AsyncSession = Depends(get_session)
):
    """签名只绑定不可复用的随机 public_id，旧整数 ID 链接在升级后失效。"""
    att = (await s.execute(select(Attachment).where(Attachment.public_id == public_id))).scalar_one_or_none()
    if att is None or not media.check_sig(public_id, exp, sig):
        raise HTTPException(403, "链接无效或已过期")
    if not att.path or not Path(att.path).is_file():
        raise HTTPException(404, "文件已经清理掉了")
    return FileResponse(att.path, media_type=att.mime or None, filename=att.name if att.kind == "file" else None)
