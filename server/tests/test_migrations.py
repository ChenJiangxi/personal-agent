"""迁移：空的 SQLite 上 `alembic upgrade head` 能跑完，建出来的表和列覆盖 models.py 里的每张表、每一列；
再用 alembic 自动对比确认没有别的出入（类型、可空、索引、唯一约束）——改了 models.py 忘了写迁移时这里会失败。"""

import os
import subprocess
import sys

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from app import models  # noqa: F401  注册所有表
from app.db import Base

from .helpers import SERVER_DIR


def test_upgrade_head_on_empty_sqlite_covers_every_model_column(tmp_path):
    path = tmp_path / "migrated.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{path}"}
    proc = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=SERVER_DIR, env=env,
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, proc.stderr[-3000:]

    engine = create_engine(f"sqlite:///{path}")
    try:
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        missing = {}
        for table in Base.metadata.sorted_tables:
            if table.name not in tables:
                missing[table.name] = "整张表没有"
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            lack = [c.name for c in table.columns if c.name not in have]
            if lack:
                missing[table.name] = lack
        assert missing == {}, f"迁移后缺的表或列：{missing}"

        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            drift = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
        assert drift == [], f"迁移后的表结构和 models.py 对不上：{drift[:10]}"
    finally:
        engine.dispose()

    cfg = Config()
    cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
    assert version == ScriptDirectory.from_config(cfg).get_current_head()
