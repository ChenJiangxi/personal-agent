"""订阅日历的 .ics 地址：不需要登录，靠链接里的密钥找到用户。"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from sqlalchemy import select

from .. import db
from ..models import User
from ..services import calfeed

router = APIRouter()


@router.get("/cal/{token}.ics")
async def feed(token: str):
    if len(token) < 20:
        raise HTTPException(404)
    async with db.session() as s:
        user = (await s.execute(select(User).where(User.calendar_token == token))).scalar_one_or_none()
        if user is None:
            raise HTTPException(404)
        body = await calfeed.build(s, user)
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Cache-Control": "private, max-age=900"})
