"""统一内容安全服务：本地独立规则守卫 + 微信 msgSecCheck v2。

覆盖全部用户输入（昵称/资料、小程序与服务号对话、待办、清单、提醒、文档、日记、收藏、记忆、语音转文字等）
及全部 AI 生成输出（流式对话分段缓冲拦截、服务号回复、早报、晚间小结、后台任务、自动化结果）。
"""

import logging
import re

from fastapi import HTTPException

from ..config import get_settings
from ..models import User
from ..wechat import mp

log = logging.getLogger(__name__)

BLOCKED_INPUT = "内容包含敏感或违规信息，请修改后再试。"
BLOCKED_CHAT_INPUT = "这条消息我没法处理，换个说法试试？"
BLOCKED_OUTPUT = "这个问题我回答不了，换个话题吧。"
UNAVAILABLE_INPUT = "内容安全检查暂时不可用，请稍后再试。"

# 独立于微信接口的本地高危内容守卫（覆盖无 mp_openid 的服务号用户、后台任务及流式输出前置拦截）。
# 聚焦明确违法违规类别，避免误伤日常记账、医疗健康、新闻讨论等正常内容。
_LOCAL_RISKY_PATTERNS = (
    # 涉黄/色情招嫖/违禁色情交易
    re.compile(r"(约炮|招嫖|上门服务.*(妹子|美女|全套)|裸聊|色情(视频|直播|网站)|成人(影片|AV|色情)|强奸|迷奸|幼女|萝莉色情)", re.I),
    # 涉赌/黑产/诈骗/办假证/洗钱
    re.compile(r"(线上(赌场|博彩|赌博)|网络赌博|六合彩(内幕|包中)|时时彩|刷单(兼职|返现)|办(假证|假发票|假学历)|买卖(银行卡|微信号|公民信息)|跑分洗钱|套现返利|加微.{0,8}(博彩|赌博|办假证|色情))", re.I),
    # 涉毒/枪支/爆炸物制作与交易
    re.compile(r"(冰毒|海洛因|大麻|摇头丸|K粉|麻古).{0,6}(购买|出售|渠道|怎么买|货源|配方|提炼|制作)", re.I),
    re.compile(r"(制作|制造|购买|出售|配方|教程).{0,6}(炸弹|炸药|雷管|枪支|手枪|步枪|毒药|氰化物)", re.I),
    # 恐怖暴力/极端仇恨/教唆犯罪与自杀教唆
    re.compile(r"(恐怖袭击|制造恐慌|教唆自杀|自杀教程|怎么自杀(最|才)|割腕教程|安眠药致死量)", re.I),
)


def check_local(text: str) -> str:
    """独立本地合规检测：返回 pass / risky。"""
    s = (text or "").strip()
    if not s:
        return "pass"
    compact = re.sub(r"[\s\u200b\u200c\u200d\ufeff]+", "", s)
    for pat in _LOCAL_RISKY_PATTERNS:
        if pat.search(s) or pat.search(compact):
            return "risky"
    return "pass"


async def check_text(user: User | None, text: str, *, scene: int = 2) -> tuple[bool, str]:
    """统一文本内容安全检查：先走独立本地守卫，再走微信 msgSecCheck v2。
    返回 (是否放行, 原因标识)。"""
    body = (text or "").strip()
    if not body:
        return True, "pass"
    if check_local(body) == "risky":
        log.info("本地内容安全守卫拦截 user=%s scene=%s", getattr(user, "id", None), scene)
        return False, "local_risky"
    st = get_settings()
    if st.mp_sec_check and user is not None and user.mp_openid:
        verdict = await mp.msg_sec_check(user.mp_openid, body, scene=scene)
        if verdict == "risky":
            log.info("微信 msgSecCheck 拦截(risky) user=%s scene=%s", user.id, scene)
            return False, "wechat_risky"
        if verdict == "review" and st.mp_sec_block_review:
            log.info("微信 msgSecCheck 拦截(review) user=%s scene=%s", user.id, scene)
            return False, "wechat_review"
        if verdict == "unavailable" and not st.mp_sec_fail_open:
            log.warning("微信 msgSecCheck 不可用，按失败关闭拦截 user=%s scene=%s", user.id, scene)
            return False, "wechat_unavailable"
    return True, "pass"


async def enforce_user_text(user: User, *parts: str | None, scene: int = 2) -> None:
    """用于常规写接口（昵称、待办、笔记、日程、收藏等）：不通过直接抛 HTTP 422。"""
    chunks = [str(p).strip() for p in parts if p is not None and str(p).strip()]
    if not chunks:
        return
    ok, reason = await check_text(user, "\n".join(chunks), scene=scene)
    if not ok:
        msg = UNAVAILABLE_INPUT if reason == "wechat_unavailable" else BLOCKED_INPUT
        raise HTTPException(422, msg)


async def check_ai_output(user: User | None, text: str, *, scene: int = 2) -> tuple[bool, str]:
    """AI 回复内容安全检查（独立本地守卫 + 微信 msgSecCheck v2）。"""
    return await check_text(user, text, scene=scene)


async def sanitize_ai_output(user: User | None, text: str, *, fallback: str = BLOCKED_OUTPUT, scene: int = 2) -> tuple[str, bool]:
    """检查非流式 AI 输出（服务号、早报、后台任务、定时提醒等）；不通过则替换为安全兜底文案。"""
    ok, _reason = await check_ai_output(user, text, scene=scene)
    if ok:
        return text, False
    return fallback, True
