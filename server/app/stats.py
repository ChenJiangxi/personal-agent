"""上线后要看的五个数（产品体验，2026-12-13 定）。在服务器上跑：

    cd server && python -m app.stats            # 最近 30 天
    python -m app.stats --days 7

只读数据库，打印给人看；不改任何东西。数据库地址和服务一样从 .env / 环境变量读。

1. 提醒送达：到点的提醒里，送出去的比例、2 分钟内送出的比例、没送达几次；
2. 说办好其实没办：聊天里模型说办好了却没调工具、自查后补办成和仍没办的次数（ProductEvent）；
3. 新用户第一周记下 3 件以上的比例（「做过的事」里的记录：提醒、清单、账、人、记忆……）；
4. 留存：注册满 7 天 / 30 天的人里，第 7 / 30 天以后还发过消息的比例；
5. 记忆被删：新记的记忆条数，和用户删掉、让它忘掉的条数（删得多说明记错的多）。
"""

import argparse
import asyncio
from datetime import timedelta

from sqlalchemy import and_, func, select

from . import db
from .config import get_settings
from .models import Activity, Memory, Message, Occurrence, ProductEvent, User
from .timeutil import utcnow

ON_TIME = timedelta(minutes=2)


def pct(a: int, b: int) -> str:
    return f"{a * 100 / b:.1f}%" if b else "—（没有数据）"


async def collect(days: int) -> list[str]:
    now = utcnow()
    since = now - timedelta(days=days)
    out = [f"统计区间：最近 {days} 天（UTC {since:%Y-%m-%d %H:%M} 起）"]
    async with db.session() as s:
        # 1. 提醒送达
        due = (await s.execute(select(Occurrence.status, Occurrence.scheduled_at, Occurrence.sent_at).where(
            Occurrence.scheduled_at >= since, Occurrence.scheduled_at < now,
            Occurrence.status.not_in(("pending", "cancelled", "skipped"))))).all()
        sent = [r for r in due if r.status != "undelivered" and r.sent_at]
        on_time = [r for r in sent if r.sent_at - r.scheduled_at <= ON_TIME]
        undelivered = sum(1 for r in due if r.status == "undelivered")
        out.append(f"1. 提醒送达：到点 {len(due)} 次，送出 {pct(len(sent), len(due))}，2 分钟内送出 {pct(len(on_time), len(due))}，"
                   f"没送达 {undelivered} 次（免打扰时段顺延的也算晚送）")

        # 2. 说办好其实没办
        turns = (await s.execute(select(func.count()).select_from(Message).where(
            Message.role == "user", Message.channel.in_(("mp", "oa")), Message.created_at >= since))).scalar_one()
        ev = dict((await s.execute(select(ProductEvent.kind, func.count()).where(
            ProductEvent.created_at >= since, ProductEvent.kind.in_(("self_check_fixed", "self_check_unfixed")))
            .group_by(ProductEvent.kind))).all())
        fixed, unfixed = ev.get("self_check_fixed", 0), ev.get("self_check_unfixed", 0)
        out.append(f"2. 说办好其实没办：聊天 {turns} 轮，自查触发 {fixed + unfixed} 次（{pct(fixed + unfixed, turns)}），"
                   f"补办成 {fixed}，仍没调工具 {unfixed}（{pct(unfixed, turns)}；其中有的本来就只是建议，不全是漏办）")

        # 3. 新用户第一周记下 3 件以上：注册满 7 天、且在区间内注册的
        cohort = (await s.execute(select(User.id, User.created_at).where(
            User.created_at >= since - timedelta(days=7), User.created_at < now - timedelta(days=7)))).all()
        active3 = 0
        for uid, created in cohort:
            n = (await s.execute(select(func.count()).select_from(Activity).where(
                Activity.user_id == uid, Activity.created_at < created + timedelta(days=7)))).scalar_one()
            active3 += n >= 3
        out.append(f"3. 第一周记下 3 件以上：注册满 7 天的 {len(cohort)} 人里 {pct(active3, len(cohort))}")

        # 4. 留存
        for d in (7, 30):
            users = (await s.execute(select(User.id, User.created_at).where(
                User.created_at >= since - timedelta(days=d), User.created_at < now - timedelta(days=d)))).all()
            kept = 0
            for uid, created in users:
                kept += bool((await s.execute(select(Message.id).where(and_(
                    Message.user_id == uid, Message.role == "user",
                    Message.created_at >= created + timedelta(days=d))).limit(1))).first())
            out.append(f"4. 第 {d} 天以后还在用：注册满 {d} 天的 {len(users)} 人里 {pct(kept, len(users))}"
                       if d == 7 else f"   第 {d} 天以后还在用：注册满 {d} 天的 {len(users)} 人里 {pct(kept, len(users))}")

        # 5. 记忆被删
        made = (await s.execute(select(func.count()).select_from(Memory).where(Memory.created_at >= since))).scalar_one()
        gone = dict((await s.execute(select(ProductEvent.kind, func.count()).where(
            ProductEvent.created_at >= since, ProductEvent.kind.in_(("memory_deleted", "memory_forgotten")))
            .group_by(ProductEvent.kind))).all())
        deleted, forgotten = gone.get("memory_deleted", 0), gone.get("memory_forgotten", 0)
        out.append(f"5. 记忆：新记 {made} 条；用户在记忆页删 {deleted} 条、让它忘掉 {forgotten} 条（{pct(deleted + forgotten, made)}）")
    return out


async def main(days: int) -> None:
    db.init(get_settings().database_url)
    try:
        for line in await collect(days):
            print(line)
    finally:
        await db.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="上线后要看的五个数")
    ap.add_argument("--days", type=int, default=30)
    asyncio.run(main(ap.parse_args().days))
