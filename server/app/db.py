from pathlib import Path

from sqlalchemy import String, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


@event.listens_for(Base, "before_insert", propagate=True)
@event.listens_for(Base, "before_update", propagate=True)
def _fit_strings(mapper, _connection, target) -> None:
    """超长的字符串按列宽截断。SQLite 不检查长度，PostgreSQL 会直接报错，这里统一成截断。"""
    for col in mapper.columns:
        n = getattr(col.type, "length", None)
        if not n or not isinstance(col.type, String):
            continue
        key = mapper.get_property_by_column(col).key
        v = getattr(target, key, None)
        if isinstance(v, str) and len(v) > n:
            setattr(target, key, v[:n])


_engine = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def init(url: str) -> None:
    global _engine, _sessionmaker
    from .config import get_settings

    st = get_settings()
    if url.startswith("sqlite"):
        db_path = url.split("///", 1)[-1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        _engine = create_async_engine(url, connect_args={"timeout": 30},
                                      pool_size=st.db_pool_size, max_overflow=st.db_max_overflow)

        @event.listens_for(_engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    else:
        _engine = create_async_engine(url, pool_pre_ping=True,
                                      pool_size=st.db_pool_size, max_overflow=st.db_max_overflow)
    _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)


async def create_all() -> None:
    from . import models  # noqa: F401  注册所有表

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dispose() -> None:
    if _engine is not None:
        await _engine.dispose()


def session() -> AsyncSession:
    if _sessionmaker is None:
        raise RuntimeError("db.init() 还没调用")
    return _sessionmaker()
