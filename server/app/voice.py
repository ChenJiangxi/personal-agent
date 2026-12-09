"""语音转文字。

服务号的语音是 AMR（8k），大多数识别接口不收，先用 ffmpeg 转成 16k 单声道 wav；
小程序录的是 mp3，直接送。识别接口用 OpenAI 兼容的 /audio/transcriptions。
"""

import asyncio
import logging

import httpx

from .config import get_settings

log = logging.getLogger(__name__)

DIRECT_FORMATS = {"mp3", "wav", "m4a", "aac", "ogg", "webm", "flac"}


class VoiceUnavailable(Exception):
    pass


def available() -> bool:
    st = get_settings()
    return bool(st.asr_base_url and st.asr_model)


# 只允许这些「单个音频文件」格式：-f 由上传的文件名决定，若放开，hls、concat 这类播放列表格式
# 能让 ffmpeg 去读服务器上的别的文件或网址
FFMPEG_INPUTS = {"amr", "mp3", "wav", "aac", "m4a", "mp4", "3gp", "ogg", "flac", "caf"}


async def to_wav(data: bytes, fmt: str) -> bytes:
    st = get_settings()
    fmt = (fmt or "").lower()
    if fmt not in FFMPEG_INPUTS:
        raise RuntimeError(f"不支持的音频格式：{fmt[:10]}")
    proc = await asyncio.create_subprocess_exec(
        st.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
        "-f", fmt, "-i", "pipe:0",
        "-ac", "1", "-ar", "16000", "-f", "wav", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(data), timeout=30)
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"ffmpeg 转换失败：{err.decode('utf-8', 'replace')[:200]}")
    return out


async def transcribe(data: bytes, fmt: str, timeout: float = 60.0) -> str:
    """fmt 是文件格式（amr / mp3 / wav …）。返回识别出的文字，可能为空。录音纪要的长段落把 timeout 调大。"""
    if not available():
        raise VoiceUnavailable()
    st = get_settings()
    fmt = (fmt or "").lower().lstrip(".")
    if fmt not in DIRECT_FORMATS:
        data, fmt = await to_wav(data, fmt or "amr"), "wav"
    files = {"file": (f"voice.{fmt}", data, f"audio/{'mpeg' if fmt == 'mp3' else fmt}")}
    form = {"model": st.asr_model, "language": "zh"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as c:
        resp = await c.post(
            f"{st.asr_base_url.rstrip('/')}/audio/transcriptions",
            data=form,
            files=files,
            headers={"Authorization": f"Bearer {st.asr_api_key}"},
        )
    if resp.status_code != 200:
        raise RuntimeError(f"语音识别 HTTP {resp.status_code}: {resp.text[:300]}")
    return (resp.json().get("text") or "").strip()
