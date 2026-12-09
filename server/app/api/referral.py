"""邀请朋友：看自己的邀请码和战绩，新用户填别人的邀请码。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import referral
from .deps import current_user, get_session

router = APIRouter()


@router.get("/referral")
async def status(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    out = await referral.status(s, user)
    await s.commit()  # 第一次看时生成邀请码
    return out


class CodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=12)


@router.post("/referral/code")
async def enter_code(body: CodeIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    why = await referral.attach(s, user, body.code)
    if why:
        raise HTTPException(400, why)
    out = await referral.status(s, user)  # 可能顺带生成自己的邀请码，放在提交之前
    await s.commit()
    return out
