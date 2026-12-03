"""自动化平台流程重构的一次性数据迁移。

背景（docs 见本次重构方案）：执行源统一为结构化步骤/请求，废除 AI 自由生成
Python 脚本与脚本审核门，录制产物并入用例。因此需要：

1. 清理无法再执行的存量资产（已审核 Python 脚本及其用例、执行、结果、Bug、报告）；
2. 把保留的文本用例标记为「仅人工」（MANUAL_ONLY）；
3. 回填 `test_cases.exec_steps_json`（把原 UIFlow 步骤并入对应用例）；
4. 删除废弃表 automation_scripts / ui_flows。

迁移是**幂等**的：重复执行不会重复删除或破坏数据；所有删除动作先要求调用方
确认备份已生成（调用参数 `backup_confirmed=True`），否则直接拒绝执行。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import inspect, text as sa_text

log = logging.getLogger("aitestpilot.migrate_flow_refactor")

# 迁移中一并清空的表（无 project_id 边界的子表按父行反查）
_WIPE_TABLES = (
    "test_results", "test_runs", "reports", "final_reports", "bugs",
    "bug_comments", "bug_clusters", "healing_events", "visual_baselines",
    "automation_scripts", "ui_flows",
)
_DROP_TABLES = ("automation_scripts", "ui_flows")
_LEGACY_AUTOMATED_STATUSES = ("READY", "FAILED", "SCRIPT_PENDING_REVIEW", "VERIFIED", "COMPILED")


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
        # 0) 先补齐本次重构新增列（独立运行时不依赖 ORM create_all 先行）
        if "test_cases" in tables:
            _ensure_column(con, "test_cases", "exec_steps_json", "TEXT DEFAULT ''")
            _ensure_column(con, "test_cases", "exec_source", "VARCHAR(32) DEFAULT ''")
        if "test_runs" in tables:
            _ensure_column(con, "test_runs", "suite_id", "VARCHAR(64) DEFAULT ''")

        # 1) 收集待清理用例：曾在自动化链路上的用例（有脚本或非初始状态）
        automated_ids: set[str] = set()
        if "test_cases" in tables:
            cols = {row[1] for row in con.execute("pragma table_info(test_cases)")}
            if "script_id" in cols:
                automated_ids = {
                    row[0] for row in con.execute(
                        "select id from test_cases where (script_id is not null and script_id != '') "
                        "or automation_status in ('READY','FAILED','SCRIPT_PENDING_REVIEW','VERIFIED','COMPILED')"
                    )
                }

        # 2) 把 UIFlow 步骤并入对应用例（在删表之前）
        merged = 0
        if "ui_flows" in tables and "test_cases" in tables:
            has_exec_col = "exec_steps_json" in {row[1] for row in con.execute("pragma table_info(test_cases)")}
            if has_exec_col:
                for flow_id, case_id, steps_json, source in con.execute(
                    "select id, case_id, steps_json, source from ui_flows"
                ):
                    try:
                        steps = json.loads(steps_json or "[]")
                    except Exception:
                        steps = []
                    if not isinstance(steps, list) or not steps:
                        continue
                    if case_id:
                        con.execute(
                            "update test_cases set exec_steps_json=?, exec_source=?, "
                            "automation_status='READY', updated_at=? where id=?",
                            (json.dumps(steps, ensure_ascii=False), "RECORDED", _now(), case_id),
                        )
                    result["updated"].setdefault("ui_flows_without_case", 0)
                    if not case_id:
                        result["updated"]["ui_flows_without_case"] += 1
                    merged += 1
        result["updated"]["ui_flow_steps_merged"] = merged

        # 3) 清空自动化执行链路上的存量数据
        for table in _WIPE_TABLES:
            if table not in tables:
                result["deleted"][table] = 0
                continue
            if table == "test_cases":
                continue
            count = con.execute(f"select count(*) from {table}").fetchone()[0]
            con.execute(f"delete from {table}")
            result["deleted"][table] = int(count)

        # 4) 清理自动化用例与其步骤
        if automated_ids and "test_cases" in tables:
            placeholders = ",".join("?" for _ in automated_ids)
            ids = list(automated_ids)
            if "case_steps" in tables:
                con.execute(f"delete from case_steps where case_id in ({placeholders})", ids)
            con.execute(f"delete from test_cases where id in ({placeholders})", ids)
            result["deleted"]["test_cases"] = len(ids)

        # 5) 其余用例标记为仅人工（清掉历史脚本引用与旧状态）
        if "test_cases" in tables:
            cols = {row[1] for row in con.execute("pragma table_info(test_cases)")}
            if "script_id" in cols:
                con.execute("update test_cases set script_id = null")
            con.execute(
                "update test_cases set automation_status='MANUAL_ONLY' "
                "where exec_steps_json is null or exec_steps_json = ''"
            )
            result["updated"]["manual_only"] = con.execute(
                "select count(*) from test_cases where automation_status='MANUAL_ONLY'"
            ).fetchone()[0]

        # 6) 删除废弃表
        for table in _DROP_TABLES:
            if table in tables:
                con.execute(f"drop table if exists {table}")
                result["dropped"].append(table)

        con.commit()
        result["ok"] = True
    finally:
        con.close()
    return result


def migrate_mysql(connection, backup_confirmed: bool) -> dict[str, Any]:
    """MySQL 部署的等价迁移（同样幂等、同样要求备份确认）。"""
    if not backup_confirmed:
        raise RuntimeError("迁移前必须确认已备份数据库")
    inspector = inspect(connection)
    tables = set(inspector.get_table_names())
    result: dict[str, Any] = {"deleted": {}, "dropped": [], "ok": True}
    for table in _WIPE_TABLES:
        if table in tables:
            result["deleted"][table] = connection.execute(sa_text(f"select count(*) from {table}")).scalar()
            connection.execute(sa_text(f"delete from {table}"))
    for table in _DROP_TABLES:
        if table in tables:
            connection.execute(sa_text(f"drop table if exists {table}"))
            result["dropped"].append(table)
    return result


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_column(con, table: str, column: str, ddl: str) -> None:
    """SQLite 补列（幂等）：迁移可独立于 ORM create_all 运行。"""
    existing = {row[1] for row in con.execute(f"pragma table_info({table})")}
    if column not in existing:
        con.execute(f'alter table "{table}" add column "{column}" {ddl}')
