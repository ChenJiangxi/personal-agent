"""第十四批的接口：健康、账单导入、录音纪要。"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Attachment, HealthMetric, LabReport, Meal, Medication, User
from ..services import billimport, health, recordings, safety
from .deps import current_user, get_session

router = APIRouter()


async def _read_upload(file: UploadFile, limit_mb: int) -> bytes:
    data = await file.read(limit_mb * 1024 * 1024 + 1)
    if len(data) > limit_mb * 1024 * 1024:
        raise HTTPException(400, f"文件太大了（超过 {limit_mb} MB）")
    return data


async def _own(s, model, oid, user, what: str):
    obj = await s.get(model, oid)
    if obj is None or obj.user_id != user.id:
        raise HTTPException(404, f"找不到这{what}")
    return obj


# ---------- 健康 ----------


@router.get("/health")
async def get_health(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return await health.overview(s, user)


class MetricIn(BaseModel):
    kind: str
    value: float
    value2: float | None = None
    measured_at: str | None = Field(default=None, max_length=16)
    note: str = Field(default="", max_length=200)


@router.post("/health/metrics")
async def add_metric(body: MetricIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await safety.enforce_user_text(user, body.note, scene=2)
    try:
        m = await health.add_metric(s, user, body.kind, body.value, body.value2, body.measured_at, body.note)
    except health.HealthError as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return health.metric_out(m, user.timezone)


@router.get("/health/metrics")
async def list_metrics(kind: str, days: int = 90, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    rows = await health.metrics(s, user, kind, max(1, min(730, days)))
    return {"items": [health.metric_out(m, user.timezone) for m in reversed(rows)]}


@router.delete("/health/metrics/{mid}")
async def delete_metric(mid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _own(s, HealthMetric, mid, user, "条记录"))
    await s.commit()
    return {"ok": True}


@router.delete("/health/meals/{mid}")
async def delete_meal(mid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _own(s, Meal, mid, user, "一餐"))
    await s.commit()
    return {"ok": True}


class ReportIn(BaseModel):
    attachment_id: int
    title: str = Field(default="", max_length=60)


@router.post("/health/reports")
async def import_report(body: ReportIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from .. import tracing
    from ..services import usage

    await safety.enforce_user_text(user, body.title, scene=2)
    att = await _own(s, Attachment, body.attachment_id, user, "个文件")
    if att.sec_status == "risky":
        raise HTTPException(422, "这份文件未通过内容安全审核")
    if await usage.over_limit(s, user):  # 识图要调模型：先看今天的用量，别等调完才记
        raise HTTPException(429, "今天用得有点多了，明天再读这份报告吧")
    try:
        async with tracing.trace("health", user.id, "读体检单"):
            r = await health.import_report(s, user, att, body.title)
    except health.HealthError as e:
        raise HTTPException(400, str(e)) from None
    except Exception:  # noqa: BLE001  看图模型出错
        raise HTTPException(503, "这次没读成，过一会儿再试") from None
    await s.commit()
    return health.report_out(r, user.timezone, att)


@router.get("/health/reports/{rid}")
async def get_report(rid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    r = await _own(s, LabReport, rid, user, "份报告")
    att = await s.get(Attachment, r.attachment_id) if r.attachment_id else None
    return health.report_out(r, user.timezone, att if att and att.user_id == user.id else None)


@router.delete("/health/reports/{rid}")
async def delete_report(rid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    await s.delete(await _own(s, LabReport, rid, user, "份报告"))
    await s.commit()
    return {"ok": True}


class MedPatch(BaseModel):
    active: bool


@router.patch("/health/medications/{mid}")
async def patch_medication(mid: int, body: MedPatch, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    m = await _own(s, Medication, mid, user, "种药")
    if not body.active and m.active:
        await health.stop_medication(s, user, m)
    elif body.active and not m.active:
        # 重新开始吃：按原来的时间重建提醒
        fresh = await health.add_medication(s, user, m.name, m.dose, m.times or [], m.note)
        await s.delete(m)
        m = fresh
    await s.commit()
    return health.medication_out(m)


# ---------- 账单导入 ----------


@router.post("/bills/import")
async def import_bills(file: UploadFile = File(...), password: str = Form(default=""),
                       user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    data = await _read_upload(file, 20)
    try:
        return await billimport.analyze(s, user, file.filename or "", data, password.strip())
    except billimport.BillImportError as e:
        raise HTTPException(400, str(e)) from None


class ConfirmIn(BaseModel):
    token: str = Field(max_length=40)
    keys: list[str] = Field(default_factory=list, max_length=30)


@router.post("/bills/import/confirm")
async def confirm_bills(body: ConfirmIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..services import money

    try:
        rows = await billimport.confirm(s, user, body.token, body.keys)
    except (billimport.BillImportError, ValueError) as e:
        raise HTTPException(400, str(e)) from None
    await s.commit()
    return {"bills": [money.bill_out(b, user) for b in rows]}


# ---------- 录音纪要 ----------


class RecIn(BaseModel):
    title: str = Field(default="", max_length=60)


class FinishRecIn(BaseModel):
    expected_parts: int = Field(ge=1, le=24)


class RetryRecIn(BaseModel):
    # 没完整提交过的录音（中途离开、旧版本录的）：用户确认后只用已经传上来的段整理
    accept_partial: bool = False


async def _rec(s, user, rid):
    try:
        return await recordings.get_own(s, user, rid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None


@router.post("/recordings")
async def create_recording(body: RecIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    from ..models import Recording
    from ..services import membership

    if not membership.is_member(user):
        raise HTTPException(403, "录音纪要是会员功能，开通会员后就能用")
    await safety.enforce_user_text(user, body.title, scene=2)

    busy = (await s.execute(select(Recording).where(Recording.user_id == user.id, Recording.status == "recording"))).scalars().all()
    for r in busy:  # 上次中途离开：不完整录音标成失败，绝不能自动整理成完整纪要
        if r.segments:
            r.status = "failed"
            r.error = "上次录音没有完整提交，未生成纪要"
        else:
            await s.delete(r)
    r = Recording(user_id=user.id, title=body.title.strip()[:60], segments=[])
    s.add(r)
    await s.commit()
    return recordings.recording_out(r, user.timezone)


@router.post("/recordings/{rid}/segments")
async def add_segment(rid: int, file: UploadFile = File(...), seconds: int = Form(default=0),
                      ordinal: int = Form(default=0), client_segment_id: str = Form(default=""),
                      user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    r = await _rec(s, user, rid)
    data = await _read_upload(file, min(30, get_settings().upload_max_mb + 10))
    try:
        await recordings.add_segment(s, user, r, data, seconds, ordinal, client_segment_id.strip())
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    await s.commit()
    return {"segments": len(r.segments or []), "seconds": r.seconds, "ordinal": ordinal}


@router.post("/recordings/{rid}/finish")
async def finish_recording(rid: int, body: FinishRecIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    r = await _rec(s, user, rid)
    if r.status == "recording":
        r.expected_parts = body.expected_parts
        try:
            await recordings.validate_complete(s, user, r)
        except ValueError as e:
            raise HTTPException(409, str(e)) from None
        r.status = "processing"
        await s.commit()
    return recordings.recording_out(r, user.timezone)


@router.post("/recordings/{rid}/retry")
async def retry_recording(rid: int, body: RetryRecIn | None = None, user: User = Depends(current_user),
                          s: AsyncSession = Depends(get_session)):
    r = await _rec(s, user, rid)
    if r.status != "failed":
        raise HTTPException(400, "只有没整理成的才能重试")
    if (r.expected_parts or 0) < 1:
        n = len(r.segments or [])
        if not n:
            raise HTTPException(409, "这段录音没有传上来的内容，删掉重录吧")
        if not (body and body.accept_partial):
            raise HTTPException(409, f"这次录音没有完整提交，只传上来 {n} 段，确认后才能用这些段整理")
        r.expected_parts = n
    try:
        await recordings.validate_complete(s, user, r)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    r.status, r.error = "processing", ""
    await s.commit()
    return recordings.recording_out(r, user.timezone)


@router.get("/recordings")
async def list_recordings(user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return {"items": [recordings.recording_out(r, user.timezone) for r in await recordings.list_for(s, user)]}


@router.get("/recordings/{rid}")
async def get_recording(rid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    return recordings.recording_out(await _rec(s, user, rid), user.timezone, full=True)


@router.delete("/recordings/{rid}")
async def delete_recording(rid: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session)):
    r = await _rec(s, user, rid)
    if r.status == "processing":
        raise HTTPException(400, "正在整理，等整理完再删")
    paths = []
    for seg in r.segments or []:
        a = await s.get(Attachment, seg.get("attachment_id"))
        if a is not None and a.user_id == user.id:
            if a.path:
                paths.append(a.path)
            await s.delete(a)
    await s.delete(r)
    await s.commit()
    from ..services.account import remove_files

    remove_files(paths)
    return {"ok": True}
