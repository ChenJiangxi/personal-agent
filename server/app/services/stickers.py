"""记事柴表情包：按这一轮做了什么挑一张，跟在回复后面发。

- 不花模型：按这一轮的动作（设了提醒、记了账、打了卡……）和用户这句话（早、晚安、谢谢）挑，挑不出就不发。
- 不刷屏：同一个人 3 分钟内最多一张（出错时的「抱歉」不受限）。
- 小程序：回复的 actions 里带 {"type": "sticker", "key", "url"}，聊天页直接显示图片。
- 服务号：上传成临时素材（3 天有效，进程内缓存 media_id）再发图片消息；客服消息 48 小时只能发 5 条，
  所以窗口里至少还剩 2 条时才发，给提醒留位置。
图片在 app/static/stickers/，由 main.py 挂在 /static/stickers/；生成脚本在品牌工作目录 round22-stickers/stickers.py。
"""

import asyncio
import logging
import random
import re
import time
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Reminder, User
from ..timeutil import now_local

log = logging.getLogger(__name__)

DIR = Path(__file__).resolve().parent.parent / "static" / "stickers"
KEYS = frozenset(p.stem for p in DIR.glob("*.png"))
GAP_SEC = 180
MEDIA_TTL = 2.5 * 86400  # 临时素材 3 天过期，提前半天重新上传
_last: dict[int, float] = {}  # user_id → 上次发表情的时间（单进程，重启后清零无所谓）
_last_key: dict[int, str] = {}  # user_id → 上次发过的表情 key（主动要表情时避免连续重复同一张）
_media: dict[str, tuple[str, float]] = {}  # key → (media_id, 上传时间)
_media_locks: dict[str, asyncio.Lock] = {}

_GREET = re.compile(r"^(hi|hello|hey|你好|您好|在吗|在不在|嗨|哈喽|喂)[!！。.~～?？]*$", re.I)
_THANKS = re.compile(r"谢谢|多谢|感谢|辛苦了|你真好|爱你")
_NIGHT = re.compile(r"晚安|我睡了|去睡了")
_MORNING = re.compile(r"^(早|早安|早上好|早呀|早啊)")
_ASK_STICKER = re.compile(r"表情包|发个表情|发张表情|来个表情|来张表情|卖个萌|斗图|贴纸|发个柴犬")
_ASK_STICKER_NEG = re.compile(r"(不要|别|不用|别老|少)发.*(表情|贴纸|图)")

_ASK_MOOD: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"加油|打气|鼓励|冲|面试|考试"), "cheer"),
    (re.compile(r"表扬|夸|棒|厉害"), "praise"),
    (re.compile(r"开心|庆祝|耶|过节|生日|派对"), "party"),
    (re.compile(r"可爱|卖萌|爱|贴贴|抱|委屈|难过"), "love"),
    (re.compile(r"累|辛苦|歇|休息|躺"), "rest"),
    (re.compile(r"早安|早上好"), "morning"),
    (re.compile(r"晚安|睡"), "night"),
    (re.compile(r"吃|饿|干饭|外卖"), "eat"),
    (re.compile(r"喝水|补水"), "water"),
    (re.compile(r"钱|发财|买|暴富"), "money"),
    (re.compile(r"道歉|抱歉|对不起"), "sorry"),
    (re.compile(r"疑惑|问号|懵"), "huh"),
    (re.compile(r"谢谢|感谢"), "thanks"),
)
_FUN_POOL = ("cheer", "love", "praise", "party", "hello", "okay", "onit", "rest", "eat", "water", "thanks", "think")

# 动作 → 表情，按先后顺序挑第一个对上的
_BY_ACTION = (
    ("occurrence_confirmed", "praise"),
    ("habit_checked", "praise"),
    ("goal_created", "cheer"),
    ("expense_added", "money"),
    ("meal_logged", "eat"),
    ("watch_created", "watch"),
    ("task_started", "search"),
    ("doc_saved", "done"),
    ("journal_saved", "noted"),
    ("item_saved", "noted"),
    ("person_saved", "noted"),
)
# 提醒标题 → 到点时配的表情
_BY_TITLE = (
    (re.compile(r"喝水|补水"), "water"),
    (re.compile(r"吃饭|午饭|晚饭|早饭|早餐|午餐|晚餐|外卖|夜宵"), "eat"),
    (re.compile(r"休息|午休|歇|眼保健操|站起来|活动"), "rest"),
    (re.compile(r"睡觉|早点睡|该睡"), "sleep"),
)


def enabled() -> bool:
    return bool(KEYS) and bool(get_settings().public_base_url)


def url(key: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/static/stickers/{key}.png"


def action(key: str) -> dict:
    return {"type": "sticker", "key": key, "url": url(key)}


def is_requested(text: str | None) -> bool:
    """用户是否明确索要表情包。"""
    t = (text or "").strip()
    if not t or _ASK_STICKER_NEG.search(t):
        return False
    return bool(_ASK_STICKER.search(t))


def _pick_requested(user_id: int, text: str) -> str:
    for pat, key in _ASK_MOOD:
        if pat.search(text) and key in KEYS:
            return key
    pool = [k for k in _FUN_POOL if k in KEYS] or sorted(KEYS)
    prev = _last_key.get(user_id)
    choices = [k for k in pool if k != prev] or pool
    return random.choice(choices)


def for_turn(user: User, text: str, actions: list[dict] | None, *, failed: bool = False) -> str | None:
    """这一轮配哪张；不配返回 None。"""
    if not enabled():
        return None
    if failed:
        return "sorry"
    t = (text or "").strip()
    if is_requested(t):
        return _pick_requested(user.id, t)
    types = [a.get("type") for a in actions or []]
    if "proposal_created" in types or "member_limit" in types:
        return None  # 有确认卡片或额度提示时别分散注意力
    n = types.count("reminder_created")
    if n:
        return "onit" if n >= 2 else "noted"
    for act_type, key in _BY_ACTION:
        if act_type in types:
            return key
    hour = now_local(user.timezone).hour
    if _NIGHT.search(t):
        return "night"
    if _MORNING.match(t) and 5 <= hour < 11:
        return "morning"
    if _THANKS.search(t):
        return "love" if "爱" in t else "thanks"
    if _GREET.match(t):
        return "hello"
    if hour < 4 and not types:
        return "sleep"
    return None


def for_reminder(r: Reminder, *, nag: bool, nag_count: int = 0) -> str | None:
    if not enabled() or r.kind not in ("notify", "habit"):
        return None
    if nag:
        return "hurry" if nag_count == 0 else None  # 只在第一次追问时配，后面的追问不再加图
    for pat, key in _BY_TITLE:
        if pat.search(r.title or ""):
            return key
    return "alert"


def take(user_id: int, key: str, *, force: bool = False) -> bool:
    """限频：3 分钟内发过就不发（「抱歉」及用户主动索要表情包除外）。拿到发送机会时记下时间。"""
    now = time.monotonic()
    if not force and key != "sorry" and now - _last.get(user_id, -1e9) < GAP_SEC:
        return False
    _last[user_id] = now
    _last_key[user_id] = key
    return True


async def _media_id(key: str) -> str:
    from ..wechat import oa

    async with _media_locks.setdefault(key, asyncio.Lock()):
        hit = _media.get(key)
        if hit and time.time() - hit[1] < MEDIA_TTL:
            return hit[0]
        # 服务号优先上传透明底微动 GIF，微信客户端不补白底；无 GIF 时兜底 PNG
        gif_path = DIR / f"{key}.gif"
        asset = gif_path if gif_path.is_file() else (DIR / f"{key}.png")
        data = await asyncio.to_thread(asset.read_bytes)
        mid = await oa.upload_image(data, asset.name)
        _media[key] = (mid, time.time())
        return mid


async def send_now(user: User, key: str) -> None:
    """关注、点菜单这类事件之后的短时窗口里发一张，不占 48 小时窗口的条数。出错就算了。"""
    from ..wechat import oa

    if not enabled() or key not in KEYS:
        return
    try:
        await oa.send_image(user.oa_openid, await _media_id(key))
    except Exception as e:  # noqa: BLE001
        log.info("服务号表情没发出去 user=%s key=%s：%s", user.id, key, e)
        _media.pop(key, None)


async def send_oa(s: AsyncSession, user: User, key: str, *, min_left: int = 4) -> bool:
    """在服务号里发一张表情。窗口里少于 min_left 条余量（默认 4：发完还剩 3 条给提醒和追问）、或出任何错，都只是不发。"""
    from ..reminders import delivery
    from ..wechat import oa

    if key not in KEYS or delivery.window_left(user) < min_left:
        return False
    try:
        await oa.send_image(user.oa_openid, await _media_id(key))
    except Exception as e:  # noqa: BLE001  表情发不出去不影响正事
        log.info("服务号表情没发出去 user=%s key=%s：%s", user.id, key, e)
        _media.pop(key, None)  # 可能是素材过期，下次重新上传
        return False
    user.oa_window_sent += 1
    await s.flush()
    return True
