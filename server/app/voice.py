"""语音转文字。两种接口：

- 默认：OpenAI 兼容的 /audio/transcriptions（ASR_BASE_URL + ASR_MODEL）。服务号的语音是 AMR（8k），
  大多数识别接口不收，先用 ffmpeg 转成 16k 单声道 wav；小程序录的是 mp3，直接送。
- ASR_PROVIDER=deepseek：DeepSeek 自己的 POST /v1/tools/asr（2026-11 起），只收 16-bit WAV / Ogg Opus、
  一次最多 120 秒。所有格式先用 ffmpeg 转成 16k 单声道 PCM，按 110 秒一段切开，逐段识别再拼起来
  （录音纪要一段 10 分钟，要切 6 段）。地址、密钥不填就用 https://api.deepseek.com 和 LLM_API_KEY。
"""

import asyncio
import io
import logging
import wave

import httpx

from .config import get_settings

log = logging.getLogger(__name__)

DIRECT_FORMATS = {"mp3", "wav", "m4a", "aac", "ogg", "webm", "flac"}


class VoiceUnavailable(Exception):
    pass


def _deepseek() -> bool:
    return (get_settings().asr_provider or "").lower() == "deepseek"


def available() -> bool:
    st = get_settings()
    if _deepseek():
        return bool(st.asr_api_key or st.llm_api_key)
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


RATE = 16000
CHUNK_SEC = 110  # DeepSeek 一次最多 120 秒，留点余量


async def to_pcm(data: bytes, fmt: str) -> bytes:
    """任意允许的音频格式 → 16k 单声道 16-bit 裸 PCM（不走 wav 头：写到管道里时 ffmpeg 填不了长度）。"""
    st = get_settings()
    fmt = (fmt or "").lower()
    if fmt not in FFMPEG_INPUTS:
        raise RuntimeError(f"不支持的音频格式：{fmt[:10]}")
    proc = await asyncio.create_subprocess_exec(
        st.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
        "-f", fmt, "-i", "pipe:0",
        "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(data), timeout=120)
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"ffmpeg 转换失败：{err.decode('utf-8', 'replace')[:200]}")
    return out


def _wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)
    return buf.getvalue()


async def _transcribe_deepseek(data: bytes, fmt: str, timeout: float) -> str:
    st = get_settings()
    pcm = await to_pcm(data, fmt or "amr")
    step = CHUNK_SEC * RATE * 2
    base = (st.asr_base_url or "https://api.deepseek.com").rstrip("/").removesuffix("/v1")
    key = st.asr_api_key or st.llm_api_key
    texts = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as c:
        for i in range(0, len(pcm), step):
            part = pcm[i:i + step]
            if len(part) < RATE * 2 * 0.3:  # 不到 0.3 秒的尾巴不送
                continue
            resp = await c.post(f"{base}/v1/tools/asr", files={"file": ("voice.wav", _wav(part), "audio/wav")},
                                headers={"Authorization": f"Bearer {key}"})
            if resp.status_code != 200:
                raise RuntimeError(f"语音识别 HTTP {resp.status_code}: {resp.text[:300]}")
            texts.append((resp.json().get("text") or "").strip())
    return "".join(t for t in texts if t)


async def transcribe(data: bytes, fmt: str, timeout: float = 60.0) -> str:
    """fmt 是文件格式（amr / mp3 / wav …）。返回识别出的文字，可能为空。录音纪要的长段落把 timeout 调大。"""
    if not available():
        raise VoiceUnavailable()
    st = get_settings()
    fmt = (fmt or "").lower().lstrip(".")
    if _deepseek():
        return await _transcribe_deepseek(data, fmt, timeout)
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
