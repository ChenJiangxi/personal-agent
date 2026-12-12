"""导出我的数据、注销账号（《个人信息保护法》要求能导出、能删；微信审核也要求有账号的小程序能注销）。

导出：一个 zip——README.txt、data.json（所有带 user_id 的表，去掉密钥、向量、服务器路径这类列）、
documents/*.md（文档正文）、files/（还在保留期里的原文件，总共最多 100 MB，超出的只列清单）。
注销：先处理家庭（建家庭的人交给最早加入的成员，没人就解散），再删用户（其余数据靠外键级联），最后删磁盘上的文件。
"""

import json
import logging
import zipfile
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Base
from ..models import Attachment, Document, Family, FamilyMember, Invite, User
from ..timeutil import now_local

log = logging.getLogger(__name__)

FILES_BUDGET = 100 * 1024 * 1024
# 不导出的列：密钥、加密的授权码、向量、服务器上的路径、订阅日历的密钥
SKIP_COLUMNS = {"secret_enc", "embedding", "path", "calendar_token", "token", "headers"}
SKIP_TABLES = {"traces", "trace_spans", "tool_calls", "usage_daily", "subscription_credits", "chat_requests"}
USER_FIELDS = ("timezone", "city", "agent_name", "agent_style", "user_title", "avatar", "nag_interval_min", "nag_max",
               "followups_enabled", "proactive_enabled", "quiet_start", "quiet_end", "briefing_enabled", "briefing_time",
               "werun", "step_goal", "reflection_enabled", "reflection_time", "created_at")

README = """这是你在「{agent}」里的全部数据（导出时间：{when}）。

- data.json：资料、记忆、聊天记录、提醒、清单、账、习惯、目标、收藏、身边的人、日记、步数、自动化、关注的话题等，
  每个表一组，字段名是英文，时间是 UTC。
- documents/：它替你写的文档，每篇一个 Markdown 文件。
- files/：你发来的图片和文件里还在保留期内的原文件。{files_note}

邮箱授权码这类密钥不在里面。
"""


def _val(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, bytes):
        return None
    return v


def _tables_with_user():
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        table = getattr(cls, "__table__", None)
        if table is None or table.name in SKIP_TABLES or "user_id" not in table.c:
            continue
        yield cls, table


async def export_zip(s: AsyncSession, user: User) -> str:
    """查库在这里做；打包（读文件、压缩）放到线程里写临时文件，不卡住别人的请求。返回临时文件路径，调用方发完后删掉。"""
    import asyncio

    from ..schemas import agent_name_of

    data: dict = {"user": {k: _val(getattr(user, k, None)) for k in USER_FIELDS}}
    for cls, table in sorted(_tables_with_user(), key=lambda x: x[1].name):
        cols = [c for c in table.c if c.name not in SKIP_COLUMNS]
        rows = (await s.execute(select(*cols).where(table.c.user_id == user.id))).all()
        if rows:
            data[table.name] = [{c.name: _val(v) for c, v in zip(cols, r)} for r in rows]
    # Invite 没有 user_id：同时导出自己发出和自己接受的邀请，并去掉 bearer token。
    invite_cols = [c for c in Invite.__table__.c if c.name not in SKIP_COLUMNS]
    invite_rows = (await s.execute(select(*invite_cols).where(
        or_(Invite.from_user_id == user.id, Invite.accepted_user_id == user.id)
    ))).all()
    if invite_rows:
        data["invites"] = []
        for row in invite_rows:
            item = {c.name: _val(v) for c, v in zip(invite_cols, row)}
            item["direction"] = "sent" if item.get("from_user_id") == user.id else "received"
            data["invites"].append(item)
    docs = [(d.id, d.title, d.content) for d in (await s.execute(select(Document).where(Document.user_id == user.id))).scalars()]
    atts = [(a.name, a.path) for a in (await s.execute(
        select(Attachment).where(Attachment.user_id == user.id).order_by(Attachment.id.desc()))).scalars() if a.path]
    header = {"agent": agent_name_of(user), "when": now_local(user.timezone).strftime("%Y-%m-%d %H:%M")}
    return await asyncio.to_thread(_write_zip, data, docs, atts, header)


def _write_zip(data: dict, docs: list, atts: list, header: dict) -> str:
    import tempfile

    fd, path = tempfile.mkstemp(prefix="pa-export-", suffix=".zip")
    skipped: list[str] = []
    with open(fd, "wb") as raw, zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("data.json", json.dumps(data, ensure_ascii=False, indent=1))
        used_names: set[str] = set()
        for did, title, content in docs:
            name = _safe(title or f"文档{did}", used_names) + ".md"
            z.writestr(f"documents/{name}", f"# {title}\n\n{content or ''}")
        used = 0
        file_names: set[str] = set()
        for name, p in atts:
            fp = Path(p)
            if not fp.is_file():
                continue
            size = fp.stat().st_size
            if used + size > FILES_BUDGET:
                skipped.append(name)
                continue
            used += size
            z.write(fp, f"files/{_safe(name or fp.name, file_names, keep_ext=True)}")
        note = f"超过 100 MB 没放进来的 {len(skipped)} 个文件：{'、'.join(skipped[:30])}" if skipped else ""
        z.writestr("README.txt", README.format(files_note=note, **header))
    return path


def _safe(name: str, used: set[str], keep_ext: bool = False) -> str:
    stem, ext = (Path(name).stem, Path(name).suffix) if keep_ext else (name, "")
    base = "".join(ch for ch in stem if ch not in '/\\:*?"<>|\0').strip()[:60] or "未命名"
    out, n = base + ext, 1
    while out in used:
        n += 1
        out = f"{base}-{n}{ext}"
    used.add(out)
    return out


async def delete_user(s: AsyncSession, user: User) -> list[str]:
    """删掉这个账号的一切，返回要删的磁盘文件。调用方提交成功后再调 remove_files。"""
    from . import family

    from ..models import AutomationRun, ListItem, SharedList, Task

    # 还在排队、正在办的后台任务和自动化先标成取消：正在跑的下一步就会停（随后整行也会随账号删掉）
    await s.execute(update(Task).where(Task.user_id == user.id, Task.status.in_(("queued", "running")))
                    .values(status="cancelled"))
    await s.execute(update(AutomationRun).where(AutomationRun.user_id == user.id,
                                                AutomationRun.status.in_(("queued", "running"))).values(status="skipped"))
    m = (await s.execute(select(FamilyMember).where(FamilyMember.user_id == user.id))).scalar_one_or_none()
    if m is not None:
        f = await s.get(Family, m.family_id)
        keeper = None  # 共享清单里这个人加的东西交给谁（留在家里，不随账号删掉）
        if f is not None and f.owner_id == user.id:
            heir = (await s.execute(select(FamilyMember).where(
                FamilyMember.family_id == f.id, FamilyMember.user_id != user.id).order_by(FamilyMember.id))).scalars().first()
            if heir is not None:
                f.owner_id = keeper = heir.user_id  # 交给最早加入的成员，家庭和共享清单都留着
        elif f is not None:
            keeper = f.owner_id
        if keeper is not None:
            shared = select(SharedList.id).where(SharedList.family_id == f.id)
            await s.execute(update(ListItem).where(ListItem.user_id == user.id, ListItem.shared_list_id.in_(shared))
                            .values(user_id=keeper))
            await s.delete(m)
            await s.flush()
        else:
            await family.leave(s, user)  # 没别人了：解散，共享清单里的东西各自变回加的人自己的
    paths = [a.path for a in (await s.execute(select(Attachment).where(Attachment.user_id == user.id))).scalars() if a.path]
    from ..models import LoginEvent, OrderArchive, PayOrder, Trace

    # 付过钱的订单另存一份（不连到任何人）：电子商务法要求交易记录自交易完成起保存不少于三年，随后订单随账号删掉
    for o in (await s.execute(select(PayOrder).where(PayOrder.user_id == user.id,
                                                      PayOrder.status.in_(("paid", "refunded"))))).scalars():
        s.add(OrderArchive(order_id=o.id, out_trade_no=o.out_trade_no, product_id=o.product_id, days=o.days, price=o.price,
                           env=o.env, status=o.status, wx_order_id=o.wx_order_id or "", paid_at=o.paid_at,
                           refunded_at=o.refunded_at, created_at=o.created_at))

    # 登录记录按法定期限留着，编号改成负数：注销后编号可能被新用户复用，不能记到新用户名下
    await s.execute(update(LoginEvent).where(LoginEvent.user_id == user.id).values(user_id=-user.id))
    from ..models import ProductEvent

    await s.execute(delete(ProductEvent).where(ProductEvent.user_id == user.id))  # 指标事件不是法定留存，随账号删
    await s.execute(delete(Trace).where(Trace.user_id == user.id))
    await s.delete(user)
    await s.flush()
    return paths


def remove_files(paths: list[str]) -> int:
    n = 0
    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
            n += 1
        except OSError:
            log.warning("删不掉文件 %s", p)
    return n


_last_export: dict[int, float] = {}


def export_allowed(user_id: int) -> bool:
    import time

    last = _last_export.get(user_id, 0)
    if time.time() - last < 600:
        return False
    _last_export[user_id] = time.time()
    return True
