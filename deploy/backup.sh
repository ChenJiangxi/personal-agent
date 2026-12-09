#!/usr/bin/env bash
# 备份数据库和上传文件。由 personal-agent-backup.timer 每天跑一次；服务启动、升级表结构前也会跑一次（pre-migrate）。
#   backup.sh            每天的备份：数据库 + 上传文件
#   backup.sh pre-migrate  只备份数据库
# 可用环境变量：
#   STATE_DIR          数据目录，默认 /var/lib/personal-agent
#   BACKUP_DIR         备份放哪，默认 $STATE_DIR/backups
#   BACKUP_KEEP_DAYS   本机留几天，默认 7（注销账号后，备份里的数据最多再留这么久，和 docs/PRIVACY.md 一致）
#   BACKUP_REMOTE      rsync 目标，如 backup@host:/backups/personal-agent/；设了就同步一份到别的机器
#   DATABASE_URL       用 PostgreSQL 时由 /etc/personal-agent/db.env 提供，改用 pg_dump
set -euo pipefail
umask 027

STATE_DIR=${STATE_DIR:-/var/lib/personal-agent}
BACKUP_DIR=${BACKUP_DIR:-$STATE_DIR/backups}
KEEP_DAYS=${BACKUP_KEEP_DAYS:-7}
TAG=${1:-daily}
STAMP=$(date +%Y%m%d-%H%M%S)
DB="$STATE_DIR/agent.db"

mkdir -p "$BACKUP_DIR"

# 启动前的备份只在真要升级表结构时做：服务崩溃反复重启时，每次都整库备份会把磁盘写满
if [ "$TAG" = "pre-migrate" ] && [ -x .venv/bin/alembic ] && .venv/bin/alembic current 2>/dev/null | grep -q "(head)"; then
  echo "表结构已是最新，不用做升级前备份"
  exit 0
fi

case "${DATABASE_URL:-}" in
  postgresql*)
    # 拆成 PGHOST、PGPASSWORD 这些环境变量再调 pg_dump：地址里的密码不出现在命令行（ps 看得到），
    # asyncpg 才认的 ?ssl=require 这类参数也不会让 pg_dump 报错
    eval "$(python3 - <<'PY'
import os, shlex
from urllib.parse import parse_qs, unquote, urlsplit
u = urlsplit(os.environ["DATABASE_URL"].replace("+asyncpg", "", 1))
env = {"PGHOST": u.hostname or "", "PGPORT": str(u.port or 5432), "PGUSER": unquote(u.username or ""),
       "PGPASSWORD": unquote(u.password or ""), "PGDATABASE": u.path.lstrip("/")}
ssl = (parse_qs(u.query).get("ssl") or parse_qs(u.query).get("sslmode") or [""])[0]
if ssl:
    env["PGSSLMODE"] = "require" if ssl in ("true", "require") else ssl
print(" ".join(f"export {k}={shlex.quote(v)}" for k, v in env.items()))
PY
)"
    pg_dump --no-owner --format=custom --file="$BACKUP_DIR/agent-$STAMP-$TAG.pgdump"
    ;;
  *)
    if [ -f "$DB" ]; then
      # SQLite 自带的在线备份：服务运行中也能拿到一致的副本（直接 cp 会丢 WAL 里的数据）
      sqlite3 "$DB" ".backup '$BACKUP_DIR/agent-$STAMP-$TAG.db'"
      gzip -f "$BACKUP_DIR/agent-$STAMP-$TAG.db"
    elif [ "$TAG" = "pre-migrate" ]; then
      echo "还没有数据库，跳过升级前备份"
    fi
    ;;
esac

if [ "$TAG" != "pre-migrate" ] && [ -d "$STATE_DIR/uploads" ]; then
  tar -C "$STATE_DIR" -czf "$BACKUP_DIR/uploads-$STAMP.tar.gz" uploads
fi

find "$BACKUP_DIR" -maxdepth 1 -type f \
  \( -name 'agent-*.db.gz' -o -name 'agent-*.pgdump' -o -name 'uploads-*.tar.gz' \) \
  -mtime +"$KEEP_DAYS" -delete
# 升级前的备份只留最近 5 份
{ ls -1t "$BACKUP_DIR"/agent-*-pre-migrate.* 2>/dev/null || true; } | tail -n +6 | while read -r f; do rm -f -- "$f"; done

if [ -n "${BACKUP_REMOTE:-}" ] && [ "$TAG" != "pre-migrate" ]; then
  rsync -a --delete "$BACKUP_DIR/" "$BACKUP_REMOTE"
fi
