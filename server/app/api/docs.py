"""文档：列表、查看、修改、删除，以及导出 Word。"""

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import User
from ..services import docs, safety
from .deps import current_user, get_session

router = APIRouter()


async def _doc(s, user, doc_id):
    try:
        return await docs.get_own(s, user, doc_id)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.get("/docs")
async def list_docs(q: str = "", user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"items": [docs.doc_out(d, user.timezone) for d in await docs.search(s, user, q)]}


@router.get("/docs/{doc_id}")
async def get_doc(doc_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return docs.doc_out(await _doc(s, user, doc_id), user.timezone, with_content=True)


class DocPatch(BaseModel):
    title: str | None = Field(default=None, max_length=100)
    content: str | None = Field(default=None, max_length=docs.MAX_CONTENT)


@router.patch("/docs/{doc_id}")
async def patch_doc(doc_id: int, body: DocPatch, user: User = Depends(current_user),
                    s: AsyncSession = Depends(get_session)):
    d = await _doc(s, user, doc_id)
    await safety.enforce_user_text(user, body.title, body.content, scene=2)
    try:
        docs.update(d, title=body.title, content=body.content)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return docs.doc_out(d, user.timezone, with_content=True)


@router.delete("/docs/{doc_id}")
async def delete_doc(doc_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _doc(s, user, doc_id))
    await s.commit()
    return {"ok": True}


@router.get("/docs/{doc_id}/file")
async def doc_file(doc_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    d = await _doc(s, user, doc_id)
    data = docs.to_docx(d)
    name = docs.filename(d)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=\"document.docx\"; filename*=UTF-8''{quote(name)}"},
    )
