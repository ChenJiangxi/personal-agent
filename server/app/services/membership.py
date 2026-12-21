"""会员：免费和会员的条数上限、只给会员的功能、买会员卡（小程序虚拟支付）。

规则见 docs/MEMBERSHIP.md。要点：
- MEMBERSHIP_ENABLED=false 时人人按会员算（还没开通虚拟支付时也能正常用）。
- 条数按用户发的消息算：免费每天 FREE_DAILY_MESSAGES 条，会员 MEMBER_DAILY_MESSAGES 条。
- 用户不说话时也在后台调模型的功能（早报、自动化、后台任务、盯着、邮箱、做图、录音纪要、关注话题、
  主动检查）只给会员。
- 买卡：服务端签好 signData，小程序 wx.requestVirtualPayment 拉起付款；到账以微信的发货通知为准，
  通知丢了由后台定时查单补上。同一笔订单只加一次天数，退款扣回。
"""

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from datetime import timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import PayOrder, UsageDaily, User
from ..timeutil import iso_local, utcnow

log = logging.getLogger(__name__)

# 只给会员的工具：在用户不说话时也会花模型的钱，或者单次成本高
MEMBER_TOOLS = {
    "start_task", "create_watch",
    "email_search", "email_read", "email_attachment", "email_send",
    "create_image",
    "automation_create", "automation_update",
    "topic_follow",
}
MEMBER_FEATURES = ["早报", "自动化", "后台任务", "邮箱", "录音纪要", "关注的话题",
                   "到点替你查好内容", "晚间复盘", "主动找你"]
UPGRADE_HINT = "这是会员功能。告诉用户开通会员后才能用，可以在「我的 → 会员」里开通；不要假装已经办了。"

PAID_STATUSES = {2, 3, 4}  # query_order：已支付待发货 / 发货中 / 已发货
REFUNDED_STATUSES = {5, 8}
CLOSED_STATUSES = {6}
ERR_ORDER_NOT_FOUND = 268490002  # /xpay/query_order：微信侧无此单（拉起失败或用户未付款取消）
NOT_FOUND_CLOSE_MINUTES = 15  # 超过 15 分钟仍不存在则自动关闭，停止无效轮询与告警刷屏
EXPIRY_REMIND_DAYS = 1  # 会员到期前 1 天内提示续费（小程序横幅 + 服务号窗口内最多 1 次）


class PayError(Exception):
    pass


def enabled() -> bool:
    return get_settings().membership_enabled


def is_member(user: User) -> bool:
    if not enabled():
        return True
    return bool(user.member_until and user.member_until > utcnow())


def products() -> list[dict]:
    raw = get_settings().member_products.strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        log.error("MEMBER_PRODUCTS 不是合法的 JSON")
        return []
    out = []
    for it in items if isinstance(items, list) else []:
        try:
            out.append({"id": str(it["id"]), "name": str(it.get("name") or it["id"]),
                        "days": int(it["days"]), "price": int(it["price"])})
        except (KeyError, TypeError, ValueError):
            log.error("MEMBER_PRODUCTS 里有一项不完整：%s", it)
    return [p for p in out if p["days"] > 0 and p["price"] > 0]


def daily_limit(user: User) -> int:
    st = get_settings()
    return st.member_daily_messages if is_member(user) else st.free_daily_messages


def tool_blocked(user: User, name: str) -> str | None:
    """免费用户调只给会员的工具时，返回给模型看的说明；能用返回 None。"""
    if name in MEMBER_TOOLS and not is_member(user):
        return UPGRADE_HINT
    return None


# ---------- 每天的条数 ----------

async def messages_today(s: AsyncSession, user: User) -> int:
    from . import usage

    n = await s.scalar(select(UsageDaily.messages).where(UsageDaily.user_id == user.id,
                                                         UsageDaily.day == usage.day_of(user)))
    return n or 0


async def take_message(s: AsyncSession, user: User) -> bool:
    """记一条用户消息；今天的条数已满返回 False（不记）。用一条带条件的 UPDATE 防并发多扣。"""
    from . import usage

    day = usage.day_of(user)
    await usage.ensure_row(s, user, day)
    cond = [UsageDaily.user_id == user.id, UsageDaily.day == day]
    if enabled():  # 没开会员制时只计数，不设条数上限
        cond.append(UsageDaily.messages < daily_limit(user))
    res = await s.execute(update(UsageDaily).where(*cond).values(messages=UsageDaily.messages + 1))
    return (res.rowcount or 0) > 0


async def give_back_message(s: AsyncSession, user: User) -> None:
    """这条没回成（模型出错）：把扣掉的一条退回去。"""
    from . import usage

    await s.execute(update(UsageDaily).where(
        UsageDaily.user_id == user.id, UsageDaily.day == usage.day_of(user), UsageDaily.messages > 0,
    ).values(messages=UsageDaily.messages - 1))


async def quota_used_up(s: AsyncSession, user: User) -> bool:
    """今天的条数是不是已经用完（只看不扣）。用来在识图、读文件这类花钱的预处理之前先拦一下。"""
    if not enabled():
        return False
    return await messages_today(s, user) >= daily_limit(user)


def limit_text(user: User) -> str:
    st = get_settings()
    if is_member(user):
        return f"今天已经聊了 {st.member_daily_messages} 条，先歇一下，明天继续。设好的提醒照常会准时叫你。"
    return (f"今天的 {st.free_daily_messages} 条免费消息用完了，明天会再有 {st.free_daily_messages} 条。"
            f"开通会员每天能聊 {st.member_daily_messages} 条，还能用早报、自动化、后台任务这些功能。"
            "设好的提醒照常会准时叫你。")


def add_days(user: User, days: int) -> None:
    """白送的天数（邀请奖励等）：在会员到期时间上叠加，过期了就从现在算。"""
    now = utcnow()
    base = user.member_until if user.member_until and user.member_until > now else now
    user.member_until = base + timedelta(days=days)


def days_left(user: User) -> int:
    if not user.member_until:
        return 0
    secs = (user.member_until - utcnow()).total_seconds()
    return max(0, int((secs + 86399) // 86400))


def expiring_soon(user: User, *, now=None) -> bool:
    """会员已生效且剩余时间在到期前 1 天内（0 < 剩余 <= 24 小时）。"""
    if not enabled() or not user.member_until:
        return False
    now = now or utcnow()
    secs = (user.member_until - now).total_seconds()
    return 0 < secs <= EXPIRY_REMIND_DAYS * 86400


def expiry_reminder_text(user: User) -> str:
    """服务号到期前 1 天温和提醒文案：仅走已打开的 48h 客服窗口，不走订阅消息，不引导小程序外付款。"""
    from ..reminders import delivery
    from ..timeutil import to_local

    now_l = to_local(utcnow(), user.timezone)
    end_l = to_local(user.member_until, user.timezone)
    delta_days = (end_l.date() - now_l.date()).days
    if delta_days <= 0:
        when = f"今天 {end_l:%H:%M}"
    elif delta_days == 1:
        when = f"明天 {end_l:%H:%M}"
    else:
        when = f"{end_l.month}月{end_l.day}日 {end_l:%H:%M}"
    link = delivery.mp_link("在小程序里查看或续费", "pages/member/index")
    return (
        f"你的会员将在 {when} 到期。到期后已设好的普通提醒和记录都会照常保留，"
        f"早报、自动化和后台任务等会员功能会先暂停、规则保留，续费后自动恢复。\n{link}"
    )


async def remind_expiring_user(s: AsyncSession, user: User) -> bool:
    """会员到期前 1 天在服务号 48h 窗口内最多发 1 次温和提示；不占到点提醒名额、不用小程序订阅额度。"""
    from ..agent.proactive import in_quiet
    from ..reminders import delivery

    now = utcnow()
    if not expiring_soon(user, now=now):
        return False
    if user.member_expiry_reminded_until is not None and user.member_expiry_reminded_until >= user.member_until:
        return False
    if in_quiet(user):
        return False
    if not await delivery.oa_allowed(s, user, "extra"):
        return False
    sent = await delivery.send_oa(s, user, expiry_reminder_text(user), ai=False)
    if not sent:
        await s.commit()
        return False
    user.member_expiry_reminded_until = user.member_until
    await s.commit()
    log.info("已发会员到期前提醒 user=%s until=%s", user.id, user.member_until.isoformat())
    return True


async def status_out(s: AsyncSession, user: User) -> dict:
    used = await messages_today(s, user)
    limit = daily_limit(user)
    return {
        "enabled": enabled(),
        "is_member": is_member(user),
        "member_until": iso_local(user.member_until, user.timezone) if user.member_until else None,
        "days_left": days_left(user),
        "expiring_soon": expiring_soon(user),
        "expiry_remind_days": EXPIRY_REMIND_DAYS,
        "messages_today": used,
        "messages_limit": limit,
        "messages_left": max(0, limit - used),
        "free_daily_messages": get_settings().free_daily_messages,
        "member_daily_messages": get_settings().member_daily_messages,
        "member_features": MEMBER_FEATURES,
        "products": products() if enabled() else [],
        "can_buy": pay_ready(),
    }


# ---------- 买卡 ----------

def _hmac(key: str, msg: str) -> str:
    return hmac.new(key.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def _app_key(env: int) -> str:
    st = get_settings()
    return st.xpay_sandbox_app_key if env == 1 else st.xpay_app_key


def pay_ready() -> bool:
    st = get_settings()
    # 没配消息推送的 Token 和 EncodingAESKey（安全模式）时，发货通知收不到也验不了，不开放购买
    return bool(enabled() and st.xpay_offer_id and _app_key(st.xpay_env) and products()
                and st.mp_push_token and st.mp_push_aes_key)


async def create_order(s: AsyncSession, user: User, product_id: str, session_key: str) -> dict:
    """下单：存一笔 created 订单，返回 wx.requestVirtualPayment 要的参数。signData 原样交给小程序，不能再改动。"""
    st = get_settings()
    if not pay_ready():
        raise PayError("会员购买还没开通")
    product = next((p for p in products() if p["id"] == product_id), None)
    if product is None:
        raise PayError("没有这个会员卡")
    if not session_key:
        raise PayError("登录状态失效，请重试")
    env = 1 if st.xpay_env == 1 else 0
    # 8–32 位，只能是数字、字母和 _-|*@，不能以 _ 开头
    out_trade_no = f"pa{user.id}x{secrets.token_hex(8)}"[:32]
    sign_data = json.dumps({
        "offerId": st.xpay_offer_id,
        "buyQuantity": 1,
        "env": env,
        "currencyType": "CNY",
        "productId": product["id"],
        "goodsPrice": product["price"],
        "outTradeNo": out_trade_no,
        "attach": str(user.id),
    }, ensure_ascii=False, separators=(",", ":"))
    s.add(PayOrder(user_id=user.id, out_trade_no=out_trade_no, product_id=product["id"], days=product["days"],
                   price=product["price"], env=env, status="created", wx_order_id=""))
    await s.flush()
    return {
        "out_trade_no": out_trade_no,
        "mode": "short_series_goods",
        "sign_data": sign_data,
        "pay_sig": _hmac(_app_key(env), "requestVirtualPayment&" + sign_data),
        "signature": _hmac(session_key, sign_data),
    }


# 改会员到期时间是「读出来、加减、写回」：同一个人的两笔订单同时到账会互相覆盖。
# 服务只跑一个进程（--workers 1），所以按用户加一把进程内的锁，锁里从数据库重新读、改完当场提交。
_locks: dict[int, asyncio.Lock] = {}


def _lock(user_id: int) -> asyncio.Lock:
    if user_id not in _locks:
        _locks[user_id] = asyncio.Lock()
    return _locks[user_id]


async def _fresh_user(s: AsyncSession, user_id: int) -> User | None:
    return await s.get(User, user_id, populate_existing=True, with_for_update=True)


async def mark_paid(s: AsyncSession, order: PayOrder, wx_order_id: str = "") -> bool:
    """created/closed → paid，并加天数，当场提交。已经加过的返回 False。
    带条件的 UPDATE 保证通知、查单、重推同时到也只加一次；本地因超时关掉的单后来到账也照样加。"""
    async with _lock(order.user_id):
        res = await s.execute(
            update(PayOrder).where(PayOrder.id == order.id, PayOrder.status.in_(("created", "closed")))
            .values(status="paid", paid_at=utcnow(), wx_order_id=(wx_order_id or order.wx_order_id or "")[:64])
        )
        if not res.rowcount:
            return False
        user = await _fresh_user(s, order.user_id)
        if user is not None:
            now = utcnow()
            base = user.member_until if user.member_until and user.member_until > now else now
            user.member_until = base + timedelta(days=order.days)
        await s.commit()
    log.info("会员到账 user=%s order=%s +%s 天", order.user_id, order.out_trade_no, order.days)
    return True


async def mark_refunded(s: AsyncSession, order: PayOrder, refund_fee: int | None = None) -> bool:
    """paid → refunded，按退款金额占比扣回天数（部分退款只扣一部分），当场提交。"""
    async with _lock(order.user_id):
        res = await s.execute(
            update(PayOrder).where(PayOrder.id == order.id, PayOrder.status == "paid")
            .values(status="refunded", refunded_at=utcnow())
        )
        if not res.rowcount:
            return False
        days = order.days
        if refund_fee and order.price and 0 < refund_fee < order.price:
            days = max(1, round(order.days * refund_fee / order.price))
        user = await _fresh_user(s, order.user_id)
        if user is not None and user.member_until:
            user.member_until = user.member_until - timedelta(days=days)
        await s.commit()
    log.info("会员退款 user=%s order=%s -%s 天", order.user_id, order.out_trade_no, days)
    return True


async def on_deliver_notify(s: AsyncSession, msg: dict) -> bool:
    """xpay_goods_deliver_notify：核对订单、用户和商品后加天数。返回 True 表示可以回 ErrCode=0。"""
    no = str(msg.get("OutTradeNo") or "")
    order = (await s.execute(select(PayOrder).where(PayOrder.out_trade_no == no))).scalar_one_or_none()
    if order is None:
        log.error("发货通知找不到订单 %s", no)
        return False  # 让微信重推；真找不到要人工查
    user = await s.get(User, order.user_id)
    goods = msg.get("GoodsInfo") or {}
    pay = msg.get("WeChatPayInfo") or {}
    if user is None or not user.mp_openid or msg.get("OpenId") != user.mp_openid:
        log.error("发货通知的用户对不上 order=%s", no)
        return False
    if goods.get("ProductId") and str(goods.get("ProductId")) != order.product_id:
        log.error("发货通知的商品对不上 order=%s %s≠%s", no, goods.get("ProductId"), order.product_id)
        return False
    if order.status == "paid":
        return True  # 微信重推
    # 不只信推送内容：向微信查一次，确认真的付了款才加天数。查不到就回失败，让微信稍后重推
    try:
        data = await _xpay_post("/xpay/query_order", {"openid": user.mp_openid, "env": order.env,
                                                      "order_id": order.out_trade_no}, order.env)
    except Exception as e:  # noqa: BLE001
        log.warning("发货通知核对订单失败 order=%s：%s", no, e)
        return False
    if int((data.get("order") or {}).get("status", -1)) not in PAID_STATUSES:
        log.error("发货通知说已付款，但微信查到的订单状态不是已付款 order=%s", no)
        return False
    await mark_paid(s, order, str(pay.get("TransactionId") or pay.get("MchOrderNo") or ""))
    await s.commit()
    return True


async def on_refund_notify(s: AsyncSession, msg: dict) -> bool:
    """xpay_refund_notify：退款成功（RetCode=0）时扣回天数。MchOrderId 是原支付的商户单号。"""
    if int(msg.get("RetCode") or 0) != 0:
        log.warning("退款没成功 order=%s：%s", msg.get("MchOrderId"), msg.get("RetMsg"))
        return True
    no = str(msg.get("MchOrderId") or "")
    order = (await s.execute(select(PayOrder).where(PayOrder.out_trade_no == no))).scalar_one_or_none()
    if order is None:
        from ..models import OrderArchive

        kept = (await s.execute(select(OrderArchive).where(OrderArchive.out_trade_no == no))).scalars().first()
        if kept is not None:  # 用户已注销：会员天数随账号没了，留存的交易记录标成已退款
            kept.status, kept.refunded_at = "refunded", utcnow()
            await s.commit()
            return True
        log.error("退款通知找不到订单 %s", no)
        return True  # 不是我们的单，重推也没用
    try:
        fee = int(msg.get("RefundFee") or 0)
    except (TypeError, ValueError):
        fee = 0
    if not await mark_refunded(s, order, fee or None) and order.status == "created":
        order.status = "refunded"
        order.refunded_at = utcnow()
        if fee:
            order.refund_fee = fee
    await s.commit()
    return True


# ---------- 查单（发货通知丢了的兜底） ----------

async def _xpay_post(path: str, body: dict, env: int, *, signed: bool = True) -> dict:
    """调 /xpay/* 服务端接口。pay_sig 签的是实际发出去的那串 body，所以先序列化再签。"""
    from ..wechat.client import WeChatAPIError, http, mp_app

    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    for attempt in (0, 1):
        params = {"access_token": await mp_app().token(force=attempt == 1)}
        if signed:
            params["pay_sig"] = _hmac(_app_key(env), f"{path}&{raw}")
        resp = await http().post(path, params=params, content=raw.encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
        try:
            data = resp.json()
        except ValueError:
            data = {"errcode": -1, "errmsg": f"HTTP {resp.status_code}"}
        code = int(data.get("errcode", 0) or 0)
        if code in (40001, 40014, 42001) and attempt == 0:
            continue
        if code != 0:
            raise WeChatAPIError(code, data.get("errmsg", ""), path)
        return data
    raise WeChatAPIError(-1, "unreachable", path)


async def check_order(s: AsyncSession, order: PayOrder) -> str:
    """主动查一次单，按结果更新。返回订单当前状态。"""
    from ..wechat.client import WeChatAPIError

    user = await s.get(User, order.user_id)
    if user is None or not user.mp_openid:
        return order.status
    now = utcnow()
    try:
        data = await _xpay_post("/xpay/query_order", {"openid": user.mp_openid, "env": order.env,
                                                      "order_id": order.out_trade_no}, order.env)
    except WeChatAPIError as e:
        if e.errcode != ERR_ORDER_NOT_FOUND:
            raise
        order.checked_at = now
        if order.status == "created" and order.created_at and now - order.created_at >= timedelta(minutes=NOT_FOUND_CLOSE_MINUTES):
            order.status = "closed"
            await s.commit()
            log.info("未付款订单在微信侧不存在，已自动关闭 order=%s", order.out_trade_no)
            return "closed"
        await s.commit()
        log.debug("订单尚未在微信侧落单 order=%s", order.out_trade_no)
        return order.status
    info = data.get("order") or {}
    status = int(info.get("status", -1))
    order.checked_at = now
    if status in PAID_STATUSES:
        if await mark_paid(s, order, str(info.get("wx_order_id") or "")) and status == 2:
            # 已付款但还没标发货（推送没成功）：手动标成已发货，免得微信那边一直挂着
            try:
                await _xpay_post("/xpay/notify_provide_goods", {"order_id": order.out_trade_no, "env": order.env},
                                 order.env)
            except Exception as e:  # noqa: BLE001  天数已经加上，标发货失败只记日志
                log.warning("标记已发货失败 order=%s：%s", order.out_trade_no, e)
    elif status in REFUNDED_STATUSES:
        rfee = int(info.get("refund_fee") or 0) or None
        if not await mark_refunded(s, order, rfee) and order.status == "created":
            order.status = "refunded"
            order.refunded_at = now
            if rfee:
                order.refund_fee = rfee
    elif status in CLOSED_STATUSES and order.status == "created":
        order.status = "closed"
    await s.commit()
    await s.refresh(order)
    return order.status


async def reconcile(s: AsyncSession) -> int:
    """后台作业：2 天内还没到账的订单，每 2 分钟查一次（前 10 分钟），之后每 30 分钟。"""
    from sqlalchemy import and_

    now = utcnow()
    rows = (await s.execute(select(PayOrder).where(
        PayOrder.status == "created",
        PayOrder.created_at >= now - timedelta(days=2),
        or_(
            PayOrder.checked_at.is_(None),
            and_(PayOrder.created_at >= now - timedelta(minutes=10), PayOrder.checked_at < now - timedelta(minutes=2)),
            PayOrder.checked_at < now - timedelta(minutes=30),
        ),
    ).order_by(PayOrder.checked_at.is_not(None), PayOrder.checked_at).limit(50))).scalars().all()
    n = 0
    for o in rows:
        try:
            await check_order(s, o)
            n += 1
        except Exception as e:  # noqa: BLE001
            log.warning("查单失败 order=%s：%s", o.out_trade_no, e)
            o.checked_at = now
            await s.commit()
    # 2 天还没付的算放弃
    await s.execute(update(PayOrder).where(PayOrder.status == "created",
                                           PayOrder.created_at < now - timedelta(days=2)).values(status="closed"))
    await s.commit()
    return n
