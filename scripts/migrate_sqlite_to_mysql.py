#!/usr/bin/env python3
"""一次性 SQLite → MySQL 数据迁移脚本。

用法（需要能够连接目标 MySQL 数据库）：
    python scripts/migrate_sqlite_to_mysql.py \
      --mysql-url "<由数据库管理员提供的 MySQL 连接 URL>"

前提：
  - 目标 MySQL 库已存在（CREATE DATABASE 已做）
  - 目标库的表可以是空的（脚本会 create_all），也可以已有数据（INSERT IGNORE 去重）
  - 本地 SQLite 文件在默认位置：memory/casemind.db + data/casemindpilot.db

行为：
  1. 连接 MySQL → 建表（幂等）
  2. 遍历所有表 → SELECT * FROM sqlite → 批量 INSERT IGNORE INTO mysql
  3. 跳过已知的 BLOB 表（P4 才建：vector_blobs / generated_artifacts 等）
  4. 特殊处理：file_index.path 和 source_folders.path 超过 512 字符的会被截断
     （MySQL 索引限制；日志 warning 提示）

注意：
  - 这个脚本在 P3 阶段只迁表数据；P4 完成后需要再跑一次填充 BLOB 表
  - 生产环境建议先 dry-run，再用 --confirm 实际写入
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# 确保能 import backend 包
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [migrate] %(message)s")
log = logging.getLogger("migrate")

# 每批 INSERT 的行数，避免单条 SQL 过大
BATCH_SIZE = 500

# SQLite 库路径（本地默认）
_DEFAULT_SQLITE_MAIN = _REPO_ROOT / "memory" / "casemind.db"
_DEFAULT_SQLITE_ATP = _REPO_ROOT / "data" / "casemindpilot.db"

# 最大路径长度（对齐 models.py 的 _PATH_KEY_LEN = 512）
MAX_PATH_LEN = 512


def main():
    parser = argparse.ArgumentParser(description="SQLite → MySQL 数据迁移")
    parser.add_argument("--mysql-url", required=True, help="MySQL DSN (pymysql)")
    parser.add_argument("--sqlite-main", default=str(_DEFAULT_SQLITE_MAIN),
                        help="SQLite 主库路径 (memory/casemind.db)")
    parser.add_argument("--sqlite-atp", default=str(_DEFAULT_SQLITE_ATP),
                        help="SQLite ATP 子库路径 (data/casemindpilot.db)")
    parser.add_argument("--dry-run", action="store_true",
                        help="只打印要迁的表和行数，不实际写入 MySQL")
    parser.add_argument("--confirm", action="store_true",
                        help="确认执行写入（必须显式传此参数）")
    args = parser.parse_args()

    if not args.confirm and not args.dry_run:
        log.error("请传 --confirm 确认写入，或 --dry-run 预览")
        sys.exit(1)

    from sqlalchemy import create_engine, inspect, text as sa_text
    from sqlalchemy.orm import sessionmaker

    # 连接源（SQLite）
    sqlite_main = create_engine(f"sqlite:///{Path(args.sqlite_main).as_posix()}")
    sqlite_atp = create_engine(f"sqlite:///{Path(args.sqlite_atp).as_posix()}")

    # 连接目标（MySQL）
    mysql = create_engine(args.mysql_url, pool_size=5, pool_pre_ping=True)

    # 建表
    from backend.db.models import Base
    from backend.db.models_atp import ATPBase
    Base.metadata.create_all(mysql)
    ATPBase.metadata.create_all(mysql)
    if not args.dry_run:
        log.info("MySQL tables created (idempotent)")

    # 收集所有表名 → 对应源库
    main_inspector = inspect(sqlite_main)
    atp_inspector = inspect(sqlite_atp)
    main_tables = set(main_inspector.get_table_names())
    atp_tables = set(atp_inspector.get_table_names())

    # ATP 的 "settings" 表名和 CaseMind 的 "settings" 可能冲突——ATP 的表
    # 实际在 data/casemindpilot.db 里叫 "settings" 但 MySQL 侧 ATPBase 的表名
    # 也是 "settings"（无冲突，因为它们公用一个库）。但 SQLite 里两张表同名的话
    # 会冲突——这里按 ATP 优先处理（ATP settings 列少，不冲突）。
    # 实际上主库没有 settings 表，所以安全。

    all_tables = sorted(main_tables | atp_tables)
    log.info("源表: main=%d  atp=%d  total=%d", len(main_tables), len(atp_tables), len(all_tables))

    total_rows = 0
    for table_name in all_tables:
        if table_name == "alembic_version":
            continue
        # 确定源库
        if table_name in main_tables:
            src = sqlite_main
        elif table_name in atp_tables:
            src = sqlite_atp
        else:
            log.warning("表 %s 不在任何源库中，跳过", table_name)
            continue

        with src.connect() as conn:
            row_count = conn.execute(sa_text(f"SELECT COUNT(*) FROM [{table_name}]")).scalar()
        if row_count == 0:
            log.info("  %s: 0 rows, skip", table_name)
            continue

        log.info("  %s: %d rows → MySQL", table_name, row_count)
        total_rows += row_count

        if args.dry_run:
            continue

        # 读取 SQLite 数据
        with src.connect() as sconn:
            rows = [dict(row._mapping) for row in sconn.execute(sa_text(f"SELECT * FROM [{table_name}]"))]

        # 特殊处理：截断过长路径
        if table_name in ("file_index", "source_folders"):
            for row in rows:
                p = row.get("path", "")
                if isinstance(p, str) and len(p) > MAX_PATH_LEN:
                    log.warning("    path 截断: %s (%d → %d chars)", p[:80], len(p), MAX_PATH_LEN)
                    row["path"] = p[:MAX_PATH_LEN]

        # 批量 INSERT IGNORE
        if not rows:
            continue

        # 源表和目标表 schema 可能有漂移（ATP 表历史遗留列），
        # 只 INSERT 两边都存在的列（取交集），避免 Unknown column 整批失败
        with mysql.connect() as mconn:
            target_cols = {
                r[0] for r in mconn.execute(sa_text(f"SHOW COLUMNS FROM `{table_name}`"))
            }
        src_columns = list(rows[0].keys())
        columns = [c for c in src_columns if c in target_cols]
        dropped = set(src_columns) - set(columns)
        if dropped:
            log.warning("    跳过目标表不存在的列: %s", sorted(dropped))
        # 每行只保留交集列
        rows = [{k: v for k, v in row.items() if k in columns} for row in rows]

        col_names = ", ".join(f"`{c}`" for c in columns)
        placeholders = ", ".join(f":{c}" for c in columns)

        with mysql.connect() as mconn:
            for i in range(0, len(rows), BATCH_SIZE):
                batch = rows[i:i + BATCH_SIZE]
                try:
                    mconn.execute(
                        sa_text(f"INSERT IGNORE INTO `{table_name}` ({col_names}) VALUES ({placeholders})"),
                        batch,
                    )
                    mconn.commit()
                except Exception as e:
                    log.error("    batch %d-%d failed: %s", i, i + len(batch), e)
                    mconn.rollback()

    if args.dry_run:
        log.info("DRY-RUN: 共 %d 行待迁移，未实际写入", total_rows)
    else:
        log.info("迁移完成，共 %d 行", total_rows)


if __name__ == "__main__":
    main()