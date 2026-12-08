"""会员：看自己的会员和今天的条数、买会员卡、付完款后马上查一次单。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import PayOrder, User
from ..services import membership
from ..wechat import mp
from ..wechat.client import WeChatAPIError
from .deps import current_user, get_session

router = APIRouter()


class OrderIn(BaseModel):
    product_id: str = Field(min_length=1, max_length=64)
    code: str = Field(min_length=1, max_length=128)  # 下单前刚调的 wx.login，用来换 session_key 签名


@router.get("/member")
async def get_member(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    out = await membership.status_out(s, user)
    out["can_buy"] = membership.pay_ready()
    return out


@router.post("/member/orders")
async def create_order(body: OrderIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    if not membership.pay_ready():
        raise HTTPException(400, "会员购买还没开通")
    try:
        info = await mp.code2session(body.code)
    except WeChatAPIError as e:
        raise HTTPException(400, f"微信登录失败：{e.errmsg}") from None
    if not user.mp_openid or info.get("openid") != user.mp_openid:
        raise HTTPException(403, "登录账号对不上，请重新打开小程序")
    try:
        params = await membership.create_order(s, user, body.product_id, info.get("session_key") or "")
    except membership.PayError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return params


@router.post("/member/orders/{out_trade_no}/check")
async def check_order(out_trade_no: str, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    """小程序付款成功回调后调一次：发货通知可能比这里晚到，也可能丢。"""
    order = (await s.execute(select(PayOrder).where(PayOrder.out_trade_no == out_trade_no,
                                                    PayOrder.user_id == user.id))).scalar_one_or_none()
    if order is None:
        raise HTTPException(404, "没有这笔订单")
    status = order.status
    if status == "created":
        try:
            status = await membership.check_order(s, order)
        except Exception:  # noqa: BLE001  微信接口出错或超时：先按没到账，后台还会接着查
            await s.rollback()
            status = order.status
    await s.refresh(user)
    out = await membership.status_out(s, user)
    out["order_status"] = status
    return out
