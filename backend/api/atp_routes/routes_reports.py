"""M4-3/M4-4：单次报告、跨运行终版报告、趋势与对比 API。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from backend.aitestpilot.db_executor import ARTIFACTS_DIR
from backend.aitestpilot.report_utils import report_name
from backend.db import Repository, get_db
from backend.services import task_registry
from ._helpers import _now, _uid


router = APIRouter()
FINAL_REPORT_DIR = ARTIFACTS_DIR / "final-reports"
REPORT_DIR = ARTIFACTS_DIR / "reports"


def _loads(value: Any, fallback: Any) -> Any:
    if isinstance(value, type(fallback)):
        return value
    try:
        parsed = json.loads(value or "")
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except Exception:  # noqa: BLE001
        return fallback


def _final_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "version": row.version,
        "run_ids": _loads(getattr(row, "run_ids_json", "[]"), []),
        "metrics": _loads(getattr(row, "metrics_json", "{}"), {}),
        "bug_summary": _loads(getattr(row, "bug_summary_json", "{}"), {}),
        "coverage": _loads(getattr(row, "coverage_json", "{}"), {}),
        "conclusion": getattr(row, "conclusion", "UNSIGNED") or "UNSIGNED",
        "signoff_note": getattr(row, "signoff_note", "") or "",
        "signed_by": getattr(row, "signed_by", "") or "",
        "signed_at": getattr(row, "signed_at", "") or "",
        "html_url": f"/api/atp/final-reports/{row.id}/html",
        "pdf_url": f"/api/atp/final-reports/{row.id}/pdf" if getattr(row, "pdf_url", "") else "",
        "created_at": getattr(row, "created_at", "") or "",
        "updated_at": getattr(row, "updated_at", "") or "",
    }


def _render_final_html(project_id: str, version: str, runs: list[Any], metrics: dict, bug_summary: dict, coverage: dict, conclusion: str, note: str) -> str:
    rows = "".join(
        f"<tr><td>{getattr(run, 'name', '')}</td><td>{getattr(run, 'status', '')}</td><td>{_loads(getattr(run, 'summary_json', '{}'), {}).get('pass_rate', 0)}%</td><td>{getattr(run, 'created_at', '')}</td></tr>"
        for run in runs
    )
    bug_rows = "".join(f"<li>{status}：{count}</li>" for status, count in sorted(bug_summary.get("status_distribution", {}).items())) or "<li>暂无 Bug</li>"
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>终版测试报告</title>
<style>body{{font-family:Arial,sans-serif;margin:32px;color:#1f2937}}h1{{font-size:28px}}h2{{margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:7px}}.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}}.card{{padding:12px;border:1px solid #ddd;border-radius:8px}}.card strong{{display:block;font-size:22px}}table{{width:100%;border-collapse:collapse}}th,td{{border:1px solid #ddd;padding:8px;text-align:left}}th{{background:#f3f4f6}}</style></head><body>
<h1>AITestPilot 终版测试报告</h1><p>项目：{project_id} · 版本：{version or '未标版本'} · 结论：{conclusion}</p>
<section class="cards"><div class="card">运行轮次<strong>{metrics.get('run_count', 0)}</strong></div><div class="card">总用例<strong>{metrics.get('total', 0)}</strong></div><div class="card">通过率<strong>{metrics.get('pass_rate', 0)}%</strong></div><div class="card">未关闭 Bug<strong>{bug_summary.get('open_count', 0)}</strong></div></section>
<h2>需求覆盖</h2><p>测试点映射率：{coverage.get('mapping_rate', 0)}%，已映射 {coverage.get('mapped_test_point_total', 0)} / {coverage.get('test_point_total', 0)}。</p>
<h2>Bug 生命周期</h2><ul>{bug_rows}</ul>
<h2>运行明细</h2><table><thead><tr><th>运行</th><th>状态</th><th>通过率</th><th>时间</th></tr></thead><tbody>{rows}</tbody></table>
<h2>签署</h2><p>{note or '尚未签署'}</p></body></html>"""


def _render_final_pdf(project_id: str, version: str, metrics: dict, bug_summary: dict, conclusion: str, note: str) -> bytes | None:
    try:
        from fpdf import FPDF
        from backend.core.fonts import find_chinese_font
        font = find_chinese_font()
        if not font:
            return None
        pdf = FPDF()
        pdf.add_page()
        pdf.add_font("zh", "", font)
        pdf.add_font("zh", "B", font)
        pdf.set_font("zh", "B", 16)
        pdf.cell(0, 10, "AITestPilot 终版测试报告", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("zh", "", 10)
        pdf.multi_cell(0, 6, f"项目：{project_id}\n版本：{version or '未标版本'}\n结论：{conclusion}\n运行轮次：{metrics.get('run_count', 0)}\n通过率：{metrics.get('pass_rate', 0)}%\n未关闭 Bug：{bug_summary.get('open_count', 0)}\n签署：{note or '尚未签署'}")
        return bytes(pdf.output())
    except Exception:  # noqa: BLE001
        return None


async def _generate_final_report(project_id: str, version: str, run_ids: list[str]) -> dict[str, Any]:
    task_id = f"atp-final-report-{_uid()}"
    task_registry.register(task_id, project_id, "atp_final_report", "生成终版测试报告", total=1)
    try:
        async for db in get_db():
            runs = await Repository("test_runs", db).list(project_id=project_id)
            selected = [run for run in runs if not run_ids or run.id in set(run_ids)]
            selected = [run for run in selected if getattr(run, "status", "") in {"PASSED", "FAILED", "BLOCKED", "CANCELED"}]
            if not selected:
                raise HTTPException(400, "没有可汇总的已完成运行")
            selected.sort(key=lambda run: getattr(run, "created_at", "") or "")
            summaries = [_loads(getattr(run, "summary_json", "{}"), {}) for run in selected]
            total = sum(int(item.get("total", 0) or 0) for item in summaries)
            passed = sum(int(item.get("passed", 0) or 0) for item in summaries)
            failed = sum(int(item.get("failed", 0) or 0) for item in summaries)
            skipped = sum(int(item.get("skipped", 0) or 0) for item in summaries)
            metrics = {
                "run_count": len(selected), "total": total, "passed": passed, "failed": failed, "skipped": skipped,
                "pass_rate": round((passed / total) * 100, 2) if total else 0,
            }
            bugs = await Repository("bugs", db).list(project_id=project_id)
            statuses = Counter(str(getattr(bug, "status", "OPEN") or "OPEN") for bug in bugs)
            bug_summary = {"total": len(bugs), "status_distribution": dict(statuses), "open_count": statuses.get("OPEN", 0) + statuses.get("REOPENED", 0)}
            reports = await Repository("reports", db).list(project_id=project_id)
            report_map = {report.run_id: report for report in reports}
            latest_report = max((report_map.get(run.id) for run in selected if report_map.get(run.id)), key=lambda report: getattr(report, "created_at", "") or "", default=None)
            coverage = _loads(getattr(latest_report, "coverage_json", "{}"), {}) if latest_report else {}
            report_id = _uid()
            FINAL_REPORT_DIR.mkdir(parents=True, exist_ok=True)
            html = _render_final_html(project_id, version, selected, metrics, bug_summary, coverage, "UNSIGNED", "")
            html_path = FINAL_REPORT_DIR / f"{report_id}.html"
            html_path.write_text(html, encoding="utf-8")
            pdf = _render_final_pdf(project_id, version, metrics, bug_summary, "UNSIGNED", "")
            pdf_url = ""
            if pdf:
                (FINAL_REPORT_DIR / f"{report_id}.pdf").write_bytes(pdf)
                pdf_url = f"/artifacts/final-reports/{report_id}.pdf"
            row = await Repository("final_reports", db).create({
                "id": report_id, "project_id": project_id, "version": version[:128],
                "run_ids_json": json.dumps([run.id for run in selected]),
                "metrics_json": json.dumps(metrics), "bug_summary_json": json.dumps(bug_summary), "coverage_json": json.dumps(coverage),
                "conclusion": "UNSIGNED", "html_url": f"/artifacts/final-reports/{report_id}.html", "pdf_url": pdf_url,
                "created_at": _now(), "updated_at": _now(),
            })
            task_registry.update(task_id, done=1, total=1, progress=100, message="终版报告已生成")
            task_registry.finish(task_id, "done", "终版报告已生成")
            return _final_to_dict(row)
    except Exception as exc:
        task_registry.finish(task_id, "failed", f"终版报告生成失败：{exc}")
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(500, f"终版报告生成失败：{exc}") from exc


@router.get("/reports")
async def list_reports(project_id: str = Query(...), req: Request = None):
    async for db in get_db():
        repo = Repository("reports", db)
        rows = await repo.list(project_id=project_id)
        runs = await Repository("test_runs", db).list(project_id=project_id)
        run_names = {run.id: report_name(run.id, getattr(run, "name", "")) for run in runs}
        return [{
            "id": r.id, "project_id": r.project_id, "run_id": r.run_id,
            "name": run_names.get(r.run_id, report_name(r.run_id)),
            "run_name": run_names.get(r.run_id, report_name(r.run_id)),
            "summary": r.summary, "risk_assessment": r.risk_assessment,
            "metrics": json.loads(r.metrics_json or "{}"),
            "html_url": f"/api/atp/reports/{r.id}/html",
            "pdf_url": f"/api/atp/reports/{r.id}/pdf" if r.pdf_url else "",
            "created_at": r.created_at,
        } for r in rows]


@router.get("/reports/{report_id}")
async def get_report(report_id: str, req: Request):
    async for db in get_db():
        obj = await Repository("reports", db).get(report_id)
        if not obj:
            raise HTTPException(404, "Not found")
        run = await Repository("test_runs", db).get(obj.run_id)
        display_name = report_name(obj.run_id, getattr(run, "name", "") if run else "")
        return {
            "id": obj.id, "name": display_name, "run_name": display_name,
            "run_id": obj.run_id, "summary": obj.summary, "risk_assessment": obj.risk_assessment,
            "metrics": _loads(obj.metrics_json, {}), "risk_items": _loads(obj.risk_items_json, []),
            "coverage_gaps": _loads(obj.coverage_gaps_json, []),
            "html_url": f"/api/atp/reports/{obj.id}/html",
            "pdf_url": f"/api/atp/reports/{obj.id}/pdf" if obj.pdf_url else "",
        }


def _artifact_path(report_id: str, suffix: str) -> Path:
    """只允许读取报告目录下按 ID 命名的产物，避免路径穿越。"""
    safe_id = Path(report_id).name
    if safe_id != report_id or not safe_id:
        raise HTTPException(400, "非法报告 ID")
    path = (REPORT_DIR / f"{safe_id}.{suffix}").resolve()
    if REPORT_DIR.resolve() not in path.parents:
        raise HTTPException(400, "非法报告路径")
    return path


async def _report_file(report_id: str, suffix: str, media_type: str):
    async for db in get_db():
        row = await Repository("reports", db).get(report_id)
        if not row:
            raise HTTPException(404, "报告不存在")
        path = _artifact_path(report_id, suffix)
        if not path.is_file():
            raise HTTPException(404, f"报告{suffix.upper()}文件不存在")
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Content-Disposition": f'inline; filename="{report_id}.{suffix}"'},
        )


@router.get("/reports/{report_id}/html")
async def get_report_html(report_id: str):
    return await _report_file(report_id, "html", "text/html")


@router.get("/reports/{report_id}/pdf")
async def get_report_pdf(report_id: str):
    return await _report_file(report_id, "pdf", "application/pdf")


@router.get("/projects/{project_id}/final-report")
async def generate_final_report(project_id: str, version: str = Query(""), run_ids: str = Query("")):
    ids = [item.strip() for item in run_ids.split(",") if item.strip()]
    return await _generate_final_report(project_id, version, ids)


@router.get("/final-reports")
async def list_final_reports(project_id: str = Query(...)):
    async for db in get_db():
        rows = await Repository("final_reports", db).list(project_id=project_id)
        return [_final_to_dict(row) for row in sorted(rows, key=lambda row: row.created_at or "", reverse=True)]


@router.get("/final-reports/{report_id}")
async def get_final_report(report_id: str):
    async for db in get_db():
        row = await Repository("final_reports", db).get(report_id)
        if not row:
            raise HTTPException(404, "终版报告不存在")
        return _final_to_dict(row)


def _final_artifact_path(report_id: str, suffix: str) -> Path:
    safe_id = Path(report_id).name
    if safe_id != report_id or not safe_id:
        raise HTTPException(400, "非法终版报告 ID")
    path = (FINAL_REPORT_DIR / f"{safe_id}.{suffix}").resolve()
    if FINAL_REPORT_DIR.resolve() not in path.parents:
        raise HTTPException(400, "非法终版报告路径")
    return path


async def _final_report_file(report_id: str, suffix: str, media_type: str):
    async for db in get_db():
        row = await Repository("final_reports", db).get(report_id)
        if not row:
            raise HTTPException(404, "终版报告不存在")
        path = _final_artifact_path(report_id, suffix)
        if not path.is_file():
            raise HTTPException(404, f"终版报告{suffix.upper()}文件不存在")
        return FileResponse(
            path,
            media_type=media_type,
            headers={"Content-Disposition": f'inline; filename="{report_id}.{suffix}"'},
        )


@router.get("/final-reports/{report_id}/html")
async def get_final_report_html(report_id: str):
    return await _final_report_file(report_id, "html", "text/html")


@router.get("/final-reports/{report_id}/pdf")
async def get_final_report_pdf(report_id: str):
    return await _final_report_file(report_id, "pdf", "application/pdf")


@router.post("/final-reports/{report_id}/sign-off")
async def sign_off_final_report(report_id: str, req: Request):
    body = await req.json()
    conclusion = str(body.get("conclusion") or "").upper()
    if conclusion not in {"PASSED", "CONDITIONAL", "FAILED"}:
        raise HTTPException(400, "conclusion 仅支持 PASSED / CONDITIONAL / FAILED")
    async for db in get_db():
        repo = Repository("final_reports", db)
        row = await repo.get(report_id)
        if not row:
            raise HTTPException(404, "终版报告不存在")
        updated = await repo.update(report_id, {
            "conclusion": conclusion,
            "signoff_note": str(body.get("note") or "")[:4000],
            "signed_by": str(body.get("signed_by") or "")[:128],
            "signed_at": _now(),
            "updated_at": _now(),
        })
        return _final_to_dict(updated)


@router.get("/projects/{project_id}/report-trends")
async def report_trends(project_id: str):
    async for db in get_db():
        runs = await Repository("test_runs", db).list(project_id=project_id)
        points = []
        for run in sorted(runs, key=lambda item: item.created_at or ""):
            if getattr(run, "status", "") not in {"PASSED", "FAILED", "BLOCKED", "CANCELED"}:
                continue
            summary = _loads(getattr(run, "summary_json", "{}"), {})
            points.append({"run_id": run.id, "name": run.name, "created_at": run.created_at, "status": run.status, "pass_rate": summary.get("pass_rate", 0), "failed": summary.get("failed", 0)})
        return {"project_id": project_id, "points": points}


@router.get("/reports/{left_id}/comparison")
async def compare_reports(left_id: str, right_id: str = Query(...)):
    async for db in get_db():
        repo = Repository("reports", db)
        left = await repo.get(left_id)
        right = await repo.get(right_id)
        if not left or not right:
            raise HTTPException(404, "报告不存在")
        if left.project_id != right.project_id:
            raise HTTPException(400, "只能对比同一项目的报告")
        lm, rm = _loads(left.metrics_json, {}), _loads(right.metrics_json, {})
        keys = ("pass_rate", "failed_count", "bug_count", "mapping_rate", "skipped_count")
        return {"left": {"id": left.id, "run_id": left.run_id, "metrics": lm}, "right": {"id": right.id, "run_id": right.run_id, "metrics": rm}, "delta": {key: (rm.get(key, 0) or 0) - (lm.get(key, 0) or 0) for key in keys}}
