"""ATP 用例体系重构二期的一次性数据迁移。

背景（见二期方案）：ATP 收敛为**纯自动化执行平台**——
  - 需求管理整体移除（统一在 CaseMind 侧）；
  - 用例只保留 WebUI / API 两类可执行用例；
  - 原「用例集」改称「场景」（表与字段不变）。

因此需要：
1. 删除 CaseMind 导入的存量「功能用例」及其描述步骤（无执行步骤、无法执行）；
2. 删除 requirements / feature_points / pipeline_runs 三张表；
3. test_cases 去掉 requirement_id / mapped_test_point_ids 两列；
4. 遗留 case_type（FUNCTIONAL 等）归一到 WEB / API。

迁移是**幂等**的：重复执行不会重复删除或破坏数据；所有删除动作先要求调用方
确认备份已生成（调用参数 `backup_confirmed=True`），否则直接拒绝执行。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, text as sa_text
from sqlalchemy.dialects import sqlite as _sqlite_dialect

log = logging.getLogger("aitestpilot.migrate_case_refactor")

# 本次下线并删除的表
_DROP_TABLES = ("requirements", "feature_points", "pipeline_runs")
# test_cases 上本次下线的列
_DROP_CASE_COLUMNS = ("requirement_id", "mapped_test_point_ids")


def migrate_sqlite(db_path: Path, backup_confirmed: bool) -> dict[str, Any]:
    """对本地 SQLite 执行迁移；返回统计结果。"""
    if not backup_confirmed:
        raise RuntimeError("迁移前必须确认已备份数据库（backup_confirmed=False 时拒绝执行）")
    if not db_path.exists():
        return {"skipped": True, "reason": "数据库文件不存在"}

    import sqlite3

    result: dict[str, Any] = {"deleted": {}, "updated": {}, "dropped": []}
    con = sqlite3.connect(db_path)
    try:
        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}

        # 1) 删除无法执行的功能用例（ATP 只保留 WebUI / API 两类）
        if "test_cases" in tables:
            cols = {row[1] for row in con.execute("pragma table_info(test_cases)")}
            doomed = [
                row[0] for row in con.execute(
                    "select id from test_cases where upper(coalesce(case_type, '')) not in ('WEB', 'API')"
                )
            ]
            if doomed and "case_steps" in tables:
                marks = ",".join("?" for _ in doomed)
                con.execute(f"delete from case_steps where case_id in ({marks})", doomed)
            if doomed:
                marks = ",".join("?" for _ in doomed)
                con.execute(f"delete from test_cases where id in ({marks})", doomed)
            result["deleted"]["legacy_cases"] = len(doomed)

            # 2) 遗留 case_type 归一到 WEB（已有执行步骤的 DOM 用例视为 WebUI 用例）
            con.execute(
                "update test_cases set case_type='WEB', execution_engine='DOM' "
                "where upper(coalesce(case_type, '')) = 'FUNCTIONAL' "
                "and upper(coalesce(execution_engine, 'DOM')) = 'DOM'"
            )
            result["updated"]["normalized_web_cases"] = con.execute(
                "select count(*) from test_cases where upper(coalesce(case_type,'')) = 'WEB'"
            ).fetchone()[0]

            # 3) 丢掉需求关联列。**必须真正删掉 requirement_id**：老表里它是
            #    NOT NULL，保留空列会让新建用例（ORM 已无此字段）插入失败。
            #    SQLite 的 DROP COLUMN 被外键定义挡住，因此走「重建表」：
            #    用 ORM 元数据建新表 → 拷共有列 → 换名。
            remaining = [c for c in _DROP_CASE_COLUMNS if c in cols]
            if remaining:
                moved = _rebuild_test_cases(con, result)
                if not moved:
                    for column in remaining:
                        try:
                            con.execute(f'alter table "test_cases" drop column "{column}"')
                        except Exception as error:  # noqa: BLE001
                            log.warning("drop column %s 失败：%s", column, error)
                            result["updated"].setdefault("columns_kept", []).append(column)

        # 4) 删除需求 / 功能点 / 流水线表
        for table in _DROP_TABLES:
            if table in tables:
                count = con.execute(f"select count(*) from {table}").fetchone()[0]
                con.execute(f"drop table if exists {table}")
                result["deleted"][table] = int(count)
                result["dropped"].append(table)

        con.commit()
        result["ok"] = True
    finally:
        con.close()
    return result


def sa_dialect():
    """SQLite 方言实例（编译 ORM 建表 DDL 用）。"""
    return _sqlite_dialect.dialect()


def _rebuild_test_cases(con: Any, result: dict[str, Any]) -> bool:
    """按 ORM 元数据重建 test_cases，丢掉已下线列（返回是否成功）。

    步骤：旧表改名 → 按 ORM 建新表 → 拷贝共有列 → 删旧表。
    任何一步失败都回滚（把旧表改回原名），不留下半个表。
    """
    try:
        from backend.db.models_atp import TestCase

        old_columns = [row[1] for row in con.execute("pragma table_info(test_cases)")]
        new_columns = [c.name for c in TestCase.__table__.columns]
        shared = [c for c in old_columns if c in new_columns]
        dropped = [c for c in old_columns if c not in new_columns]

        # 原生 sqlite3 连接不能直接给 SQLAlchemy 建表；先按 sqlite 方言编译 DDL
        from sqlalchemy.schema import CreateTable
        ddl = str(CreateTable(TestCase.__table__).compile(dialect=sa_dialect()))

        con.execute('alter table "test_cases" rename to "test_cases__legacy"')
        con.execute(ddl)
        cols = ", ".join(f'"{c}"' for c in shared)
        con.execute(f'insert into "test_cases" ({cols}) select {cols} from "test_cases__legacy"')
        con.execute('drop table "test_cases__legacy"')
        result["updated"]["rebuilt_test_cases"] = {
            "kept": len(shared), "dropped": dropped,
        }
        return True
    except Exception as error:  # noqa: BLE001 - 回滚到旧表，避免留下半个结构
        log.warning("重建 test_cases 失败，回退旧表：%s", error)
        try:
            tables = {row[0] for row in con.execute(
                "select name from sqlite_master where type='table'")}
            if "test_cases__legacy" in tables:
                if "test_cases" in tables:
                    con.execute('drop table "test_cases"')
                con.execute('alter table "test_cases__legacy" rename to "test_cases"')
        except Exception:  # noqa: BLE001
            pass
        return False


def migrate_mysql(connection, backup_confirmed: bool) -> dict[str, Any]:
    """MySQL 部署的等价迁移（同样幂等、同样要求备份确认）。"""
    if not backup_confirmed:
        raise RuntimeError("迁移前必须确认已备份数据库")
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    result: dict[str, Any] = {"deleted": {}, "dropped": [], "ok": True}

    if "test_cases" in tables:
        columns = {c["name"] for c in inspector.get_columns("test_cases")}
        if "case_steps" in tables:
            connection.execute(sa_text(
                "delete from case_steps where case_id in "
                "(select id from test_cases where upper(coalesce(case_type,'')) not in ('WEB','API'))"
            ))
        result["deleted"]["legacy_cases"] = connection.execute(sa_text(
            "select count(*) from test_cases where upper(coalesce(case_type,'')) not in ('WEB','API')"
        )).scalar()
        connection.execute(sa_text(
            "delete from test_cases where upper(coalesce(case_type,'')) not in ('WEB','API')"
        ))
        connection.execute(sa_text(
            "update test_cases set case_type='WEB', execution_engine='DOM' "
            "where upper(coalesce(case_type,'')) = 'FUNCTIONAL' and upper(coalesce(execution_engine,'DOM')) = 'DOM'"
        ))
        for column in _DROP_CASE_COLUMNS:
            if column in columns:
                try:
                    connection.execute(sa_text(f'alter table test_cases drop column "{column}"'))
                except Exception as error:  # noqa: BLE001
                    log.warning("drop column %s 失败：%s", column, error)

    for table in _DROP_TABLES:
        if table in tables:
            result["deleted"][table] = connection.execute(
                sa_text(f"select count(*) from {table}")
            ).scalar()
            connection.execute(sa_text(f"drop table if exists {table}"))
            result["dropped"].append(table)
    return result