"""M1-1 第 3 点：CaseMind 项目删除时的 ATP 数据级联清理/统计。

用户已确认策略为**级联删除**：删 CaseMind 项目时一并清除该项目的 ATP 环境配置与
执行数据，不留孤儿。删除是破坏性操作，因此：

- :func:`count_project_data` 只读统计（删除前二次确认弹窗高亮展示数据量）
- :func:`purge_project_data` 实际清理，**最佳努力**：逐表容错，任何失败都不让
  CaseMind 的项目删除流程失败（红线），并把结果如实回报。

清理范围 = 以 project_id 归属的 ATP 行 + 以 project_name 关联的环境配置行。
子表（case_steps / test_results）无 project_id，按已删父行 id 反查清理。
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import delete, func, select

log = logging.getLogger("aitestpilot.project_purge")

# 直接以 project_id 归属的表（ORM 模型名, 中文标签）
_DIRECT_TABLES: tuple[tuple[str, str], ...] = (
    ("api_specs", "接口文档"),
    ("knowledge_points", "知识点"),
    ("test_cases", "用例"),
    ("test_runs", "执行"),
    ("bugs", "Bug"),
    ("bug_comments", "Bug 处理记录"),
    ("reports", "报告"),
    ("final_reports", "终版报告"),
    ("visual_baselines", "视觉基线"),
    ("chat_messages", "PILOT 对话"),
    ("bug_clusters", "Bug 聚类"),
    ("execution_modes", "执行模式配置"),
    ("api_keys", "API Key"),
    ("webhook_configs", "Webhook"),
    # M5-1 元素库（页面 + 元素都是项目资产，删项目时一并清）
    ("ui_pages", "元素库页面"),
    ("ui_elements", "元素库元素"),
    # 场景（WebUI/API 用例的混合有序串联，属项目资产）
    ("test_suites", "场景"),
)


def _missing_table_error(error: Exception) -> bool:
    """兼容历史本地库：启动升级前可能尚不存在后来新增的 ATP 表。"""
    text = str(error).lower()
    return "no such table" in text or "doesn't exist" in text or "does not exist" in text


async def _counts_async(project_name: str) -> dict[str, int]:
    from backend.db.engine import async_session_factory
    from backend.db.models_atp import ATPProject, get_model

    counts: dict[str, int] = {}
    async with async_session_factory() as session:
        for table_name, _label in _DIRECT_TABLES:
            try:
                model = get_model(table_name)
                col = getattr(model, "project_id", None)
                if col is None:
                    continue
                n = await session.scalar(
                    select(func.count()).select_from(model).where(col == project_name)
                )
                if n:
                    counts[table_name] = int(n)
            except Exception:  # noqa: BLE001 - 统计尽力而为
                continue
        try:
            n = await session.scalar(
                select(func.count()).select_from(ATPProject).where(
                    ATPProject.project_name == project_name
                )
            )
            if n:
                counts["project_env"] = int(n)
        except Exception:  # noqa: BLE001
            pass
    return counts


async def _purge_async(project_name: str) -> dict[str, Any]:
    from backend.db.engine import async_session_factory
    from backend.db.models_atp import ATPProject, CaseStep, TestResult, get_model

    counts: dict[str, int] = {}
    errors: list[str] = []
    async with async_session_factory() as session:
        # 先取子表父 id 集合（子表无 project_id，须按父行反查）
        case_ids: list[str] = []
        run_ids: list[str] = []
        try:
            case_ids = list((await session.scalars(
                select(get_model("test_cases").id).where(
                    get_model("test_cases").project_id == project_name
                )
            )).all())
        except Exception:  # noqa: BLE001
            pass
        try:
            run_ids = list((await session.scalars(
                select(get_model("test_runs").id).where(
                    get_model("test_runs").project_id == project_name
                )
            )).all())
        except Exception:  # noqa: BLE001
            pass

        # 子表先删（避免悬挂引用）
        try:
            if case_ids:
                res = await session.execute(
                    delete(CaseStep).where(CaseStep.case_id.in_(case_ids))
                )
                if res.rowcount:
                    counts["case_steps"] = int(res.rowcount)
        except Exception as e:  # noqa: BLE001
            errors.append(f"case_steps: {e}")
        try:
            if run_ids:
                res = await session.execute(
                    delete(TestResult).where(TestResult.run_id.in_(run_ids))
                )
                if res.rowcount:
                    counts["test_results"] = int(res.rowcount)
        except Exception as e:  # noqa: BLE001
            errors.append(f"test_results: {e}")

        # 主表逐张删
        for table_name, _label in _DIRECT_TABLES:
            try:
                model = get_model(table_name)
                col = getattr(model, "project_id", None)
                if col is None:
                    continue
                res = await session.execute(delete(model).where(col == project_name))
                if res.rowcount:
                    counts[table_name] = int(res.rowcount)
            except Exception as e:  # noqa: BLE001 - 单表失败不阻断其余清理
                if not _missing_table_error(e):
                    errors.append(f"{table_name}: {e}")

        # 环境配置行（关联键是 project_name）
        try:
            res = await session.execute(
                delete(ATPProject).where(ATPProject.project_name == project_name)
            )
            if res.rowcount:
                counts["project_env"] = int(res.rowcount)
        except Exception as e:  # noqa: BLE001
            errors.append(f"project_env: {e}")

        await session.commit()

    return {"ok": not errors, "counts": counts, "errors": errors}


def _run_sync(coro_factory):
    """在「可能已有运行中事件循环」的环境下安全执行协程。

    必须先探测循环再创建协程——若先 `_fn()` 造出协程、再被 asyncio.run 拒绝，
    会留下 "coroutine was never awaited" 的泄漏（真实踩到过）。
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # 无运行中的循环（同步调用方）→ 直接跑
        return asyncio.run(coro_factory())

    # 已有循环（如异步端点内调用）→ 另起线程跑，避免嵌套 loop 冲突
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_factory())).result()


def count_project_data(project_name: str) -> dict[str, int]:
    """只读统计该项目在 ATP 侧的数据量（删除前二次确认为用户展示其代价）。"""
    if not project_name:
        return {}
    try:
        return _run_sync(lambda: _counts_async(project_name))
    except Exception:  # noqa: BLE001 - 统计失败不该阻塞删除确认
        return {}


def purge_project_data(project_name: str) -> dict[str, Any]:
    """级联清理该项目的 ATP 数据（用户已确认策略）。最佳努力，不抛异常。"""
    if not project_name:
        return {"ok": False, "counts": {}, "errors": ["empty project name"]}
    try:
        return _run_sync(lambda: _purge_async(project_name))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "counts": {}, "errors": [str(e)]}


__all__ = [
    "count_project_data",
    "purge_project_data",
]
