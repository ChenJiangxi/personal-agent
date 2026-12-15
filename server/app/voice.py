"""语音转文字。三种接口：

- 默认：OpenAI 兼容的 /audio/transcriptions（ASR_BASE_URL + ASR_MODEL）。所有允许格式统一经 ffmpeg
  做人声带通、动态音量归一与首尾静音垫片后转为 16k 单声道 wav，提升手机近讲/轻声场景识别率。
- ASR_PROVIDER=deepseek：DeepSeek POST /v1/tools/asr，只收 16-bit WAV / Ogg Opus、一次最多 120 秒。
  所有格式经 ffmpeg 预处理转为 16k 单声道 PCM，按 110 秒分段识别再拼接。
- ASR_PROVIDER=volcengine：火山引擎豆包录音文件识别极速版（BigModel Flash ASR），同步返回，
  默认资源 ID volc.bigasr.auc_turbo（可通过 ASR_MODEL 覆盖），开启智能标点与 ITN 数字规整。
"""

import asyncio
import base64
import io
import logging
import uuid
import wave

import httpx

from .config import get_settings

log = logging.getLogger(__name__)

DIRECT_FORMATS = {"mp3", "wav", "m4a", "aac", "ogg", "webm", "flac"}
VOLC_FLASH_URL = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"
VOLC_DEFAULT_RESOURCE = "volc.bigasr.auc_turbo"

# 人声预处理：切掉 80Hz 以下喷麦/握持轰鸣与 7.6kHz 以上杂音，动态提升轻声响度（上限 10x 避免放大静默底噪），
# 首尾补 150ms / 200ms 静音垫片避免 ASR 模型吞掉开头或末尾音节。
VOICE_FILTER = (
    "aformat=channel_layouts=mono,"
    "highpass=f=80,lowpass=f=7600,"
    "dynaudnorm=f=100:g=5:p=0.9:m=10:b=1,"
    "adelay=150,apad=pad_dur=0.2"
)


class VoiceUnavailable(Exception):
    pass


def _provider() -> str:
    return (get_settings().asr_provider or "").strip().lower()


def _deepseek() -> bool:
    return _provider() == "deepseek"


def _volcengine() -> bool:
    return _provider() == "volcengine"


def available() -> bool:
    st = get_settings()
    if _deepseek():
        return bool(st.asr_api_key or st.llm_api_key)
    if _volcengine():
        return bool(st.asr_api_key)
    return bool(st.asr_base_url and st.asr_model)


# 只允许这些「单个音频文件」格式：-f 由上传的文件名决定，若放开，hls、concat 这类播放列表格式
# 能让 ffmpeg 去读服务器上的别的文件或网址
FFMPEG_INPUTS = {"amr", "mp3", "wav", "aac", "m4a", "mp4", "3gp", "ogg", "flac", "caf"}


async def to_wav(data: bytes, fmt: str) -> bytes:
    """任意允许格式 → 经人声预处理后的 16k 单声道 16-bit WAV（带准确文件头）。"""
    pcm = await to_pcm(data, fmt)
    return _wav(pcm)


RATE = 16000
CHUNK_SEC = 110  # DeepSeek 一次最多 120 秒，留点余量


async def to_pcm(data: bytes, fmt: str) -> bytes:
    """任意允许的音频格式 → 经人声预处理后的 16k 单声道 16-bit 裸 PCM。"""
    st = get_settings()
    fmt = (fmt or "").lower()
    if fmt not in FFMPEG_INPUTS:
        raise RuntimeError(f"不支持的音频格式：{fmt[:10]}")
    proc = await asyncio.create_subprocess_exec(
        st.ffmpeg_path, "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "pipe",
        "-f", fmt, "-i", "pipe:0",
        "-af", VOICE_FILTER,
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


async def _transcribe_volcengine(data: bytes, fmt: str, timeout: float) -> str:
    st = get_settings()
    pcm = await to_pcm(data, fmt or "amr")
    step = CHUNK_SEC * RATE * 2
    url = (st.asr_base_url or VOLC_FLASH_URL).strip()
    resource_id = (st.asr_model or VOLC_DEFAULT_RESOURCE).strip()
    key = st.asr_api_key
    texts = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as c:
        for i in range(0, len(pcm), step):
            part = pcm[i:i + step]
            if len(part) < RATE * 2 * 0.3:
                continue
            headers = {
                "Content-Type": "application/json",
                "X-Api-Key": key,
                "X-Api-Resource-Id": resource_id,
                "X-Api-Request-Id": str(uuid.uuid4()),
                "X-Api-Sequence": "-1",
            }
            payload = {
                "user": {"uid": "foldie"},
                "audio": {
                    "format": "wav",
                    "data": base64.b64encode(_wav(part)).decode("ascii"),
                },
                "request": {
                    "model_name": "bigmodel",
                    "enable_itn": True,
                    "enable_punc": True,
                },
            }
            resp = await c.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"火山语音识别 HTTP {resp.status_code}: {resp.text[:300]}")
            status = resp.headers.get("X-Api-Status-Code", "")
            if status == "20000003":  # 静音音频
                continue
            if status and status != "20000000":
                msg = resp.headers.get("X-Api-Message", "")
                raise RuntimeError(f"火山语音识别失败 code={status} msg={msg}")
            body = resp.json()
            text = ((body.get("result") or {}).get("text") or "").strip()
            if text:
                texts.append(text)
    return "".join(texts)


async def transcribe(data: bytes, fmt: str, timeout: float = 60.0) -> str:
    """fmt 是文件格式（amr / mp3 / wav …）。返回识别出的文字，可能为空。录音纪要的长段落把 timeout 调大。"""
    if not available():
        raise VoiceUnavailable()
    st = get_settings()
    fmt = (fmt or "").lower().lstrip(".")
    if _deepseek():
        return await _transcribe_deepseek(data, fmt, timeout)
    if _volcengine():
        return await _transcribe_volcengine(data, fmt, timeout)
    if fmt in FFMPEG_INPUTS:
        data, fmt = await to_wav(data, fmt or "amr"), "wav"
    elif fmt not in DIRECT_FORMATS:
        data, fmt = await to_wav(data, "amr"), "wav"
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
