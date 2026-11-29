"""看全链路记录。在 server/ 目录下运行：

  python -m scripts.traces                      最近 24 小时的概况：每种运行多少次、失败率、平均耗时、token、用了几次备用模型
  python -m scripts.traces list [--user 12] [--kind chat] [--errors] [--hours 24] [--limit 30]
  python -m scripts.traces show <记录编号前几位>   一次运行的每一步：模型调用、工具调用、耗时、出错原因

只读数据库，不改任何东西。
"""

import argparse
import asyncio
from datetime import timedelta

from sqlalchemy import case, func, select

from app import db
from app.config import get_settings
from app.models import Trace, TraceSpan
from app.timeutil import to_local, utcnow


def _t(dt) -> str:
    return to_local(dt, get_settings().default_timezone).strftime("%m-%d %H:%M:%S")


async def summary(hours: int) -> None:
    since = utcnow() - timedelta(hours=hours)
    async with db.session() as s:
        rows = (await s.execute(
            select(Trace.kind, func.count(), func.sum(case((Trace.status == "error", 1), else_=0)), func.avg(Trace.ms),
                   func.sum(Trace.tokens_in), func.sum(Trace.tokens_out), func.sum(case((Trace.fallback_used.is_(True), 1), else_=0)))
            .where(Trace.started_at >= since).group_by(Trace.kind).order_by(func.count().desc())
        )).all()
        slow = (await s.execute(
            select(TraceSpan.name, TraceSpan.kind, func.count(), func.avg(TraceSpan.ms),
                   func.sum(case((TraceSpan.ok.is_(False), 1), else_=0)))
            .join(Trace, Trace.id == TraceSpan.trace_id).where(Trace.started_at >= since)
            .group_by(TraceSpan.name, TraceSpan.kind).order_by(func.avg(TraceSpan.ms).desc()).limit(8)
        )).all()
    print(f"最近 {hours} 小时")
    print(f"{'种类':<12}{'次数':>6}{'失败':>6}{'平均耗时':>10}{'输入 token':>12}{'输出 token':>12}{'备用模型':>8}")
    for kind, n, err, ms, tin, tout, fb in rows:
        print(f"{kind:<12}{n:>6}{int(err or 0):>6}{int(ms or 0):>8}ms{int(tin or 0):>12}{int(tout or 0):>12}{int(fb or 0):>8}")
    if slow:
        print("\n最慢的几步")
        for name, kind, n, ms, bad in slow:
            print(f"  {kind:<5}{name:<36}{n:>5} 次  平均 {int(ms or 0)}ms  失败 {int(bad or 0)}")


async def list_(user: int | None, kind: str | None, errors: bool, hours: int, limit: int) -> None:
    q = select(Trace).where(Trace.started_at >= utcnow() - timedelta(hours=hours))
    if user:
        q = q.where(Trace.user_id == user)
    if kind:
        q = q.where(Trace.kind == kind)
    if errors:
        q = q.where(Trace.status == "error")
    async with db.session() as s:
        rows = (await s.execute(q.order_by(Trace.started_at.desc()).limit(limit))).scalars().all()
    for t in rows:
        flag = "✗" if t.status == "error" else " "
        fb = " 备用" if t.fallback_used else ""
        print(f"{flag} {t.id[:10]} {_t(t.started_at)} {t.kind:<11} 用户{t.user_id or '-':<5} {t.ms:>6}ms "
              f"模型{t.llm_calls:>2} 工具{t.tool_calls:>2} {t.tokens_in}/{t.tokens_out}{fb}  {t.title[:40]}"
              + (f"\n    {t.error}" if t.error else ""))


async def show(prefix: str) -> None:
    async with db.session() as s:
        t = (await s.execute(select(Trace).where(Trace.id.like(f"{prefix}%")).limit(1))).scalar_one_or_none()
        if t is None:
            print("找不到这条记录")
            return
        spans = (await s.execute(select(TraceSpan).where(TraceSpan.trace_id == t.id).order_by(TraceSpan.offset_ms, TraceSpan.id))).scalars().all()
    print(f"{t.id}  {t.kind}  用户 {t.user_id}  {_t(t.started_at)}  {t.status}  {t.ms}ms  {t.title}")
    if t.error:
        print(f"出错：{t.error}")
    for sp in spans:
        mark = "  " if sp.ok else "✗ "
        extra = f" {sp.provider} {sp.tokens_in}/{sp.tokens_out} token" if sp.kind == "llm" else ""
        print(f"{mark}+{sp.offset_ms:>6}ms {sp.kind:<5}{sp.name:<36}{sp.ms:>6}ms{extra}" + (f"\n      {sp.detail}" if sp.detail else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description="看全链路记录")
    sub = ap.add_subparsers(dest="cmd")
    lp = sub.add_parser("list")
    lp.add_argument("--user", type=int)
    lp.add_argument("--kind")
    lp.add_argument("--errors", action="store_true")
    lp.add_argument("--hours", type=int, default=24)
    lp.add_argument("--limit", type=int, default=30)
    sp = sub.add_parser("show")
    sp.add_argument("id")
    ap.add_argument("--hours", type=int, default=24)
    a = ap.parse_args()
    db.init(get_settings().database_url)

    async def go():
        try:
            if a.cmd == "list":
                await list_(a.user, a.kind, a.errors, a.hours, a.limit)
            elif a.cmd == "show":
                await show(a.id)
            else:
                await summary(a.hours)
        finally:
            await db.dispose()

    asyncio.run(go())


if __name__ == "__main__":
    main()
