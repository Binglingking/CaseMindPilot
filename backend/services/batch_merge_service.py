"""Merge a batch folder into a single deliverable file.

testcase  → one .xlsx with one sheet per unit (cases of that unit).
xmind     → one .md, each unit's `# ...` rewritten to `## ...`, then
            wrapped under a new root `# <batch_name>`.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment

from backend.core.project import project_manager
from backend.schemas.batch import BatchManifest, BatchUnit
from backend.services import batch_service
from backend.services.excel_service import (
    COLUMNS, _DEFAULT_COL_WIDTH, _apply_style, _split_numbered,
)


_INVALID_SHEET_CHARS = re.compile(r'[\\/?*\[\]:]')


def _safe_sheet_name(name: str, used: set[str]) -> str:
    s = _INVALID_SHEET_CHARS.sub("_", (name or "").strip())[:30] or "unit"
    candidate = s
    n = 2
    while candidate in used:
        suffix = f"_{n}"
        candidate = s[: 30 - len(suffix)] + suffix
        n += 1
    used.add(candidate)
    return candidate


def _format_steps(steps_arr) -> str:
    if isinstance(steps_arr, list):
        return "\n".join(
            f"{s.get('step', j+1)}. {s.get('action', '')} {s.get('data', '')}".strip()
            if isinstance(s, dict)
            else f"{j+1}. {s}"
            for j, s in enumerate(steps_arr)
        )
    return str(steps_arr or "")


def _format_list_field(val) -> str:
    if isinstance(val, list):
        return "\n".join(
            str(v) if not isinstance(v, dict) else json.dumps(v, ensure_ascii=False)
            for v in val
        )
    return str(val or "")


def _format_refs(refs) -> str:
    if not refs:
        return ""
    if isinstance(refs, list):
        out = []
        for r in refs:
            if isinstance(r, dict):
                src = r.get("source") or r.get("file") or ""
                idx = r.get("index", "")
                out.append(f"[{src} #{idx}]" if src else json.dumps(r, ensure_ascii=False))
            else:
                out.append(str(r))
        return "\n".join(out)
    return str(refs)


def _write_unit_sheet(ws, cases: list[dict]) -> None:
    headers = [c[0] for c in COLUMNS]
    for ci, h in enumerate(headers, 1):
        ws.cell(row=1, column=ci, value=h)
    for ri, c in enumerate(cases):
        steps_text = _format_steps(c.get("steps"))
        pre = _format_list_field(c.get("preconditions"))
        expected = _format_list_field(c.get("expected") or c.get("expected_result"))
        if not expected and isinstance(c.get("steps"), list):
            tmp = []
            for j, s in enumerate(c["steps"]):
                if isinstance(s, dict) and s.get("expected"):
                    idx = s.get("index") or s.get("step") or j + 1
                    tmp.append(f"{idx}. {s['expected']}")
            if tmp:
                expected = "\n".join(tmp)
        values = [
            ri + 1,
            c.get("catalog") or c.get("suite") or "",
            c.get("module", ""),
            c.get("sub_item") or c.get("sub_item_base", ""),
            c.get("name") or c.get("title", ""),
            _split_numbered(pre),
            _split_numbered(steps_text),
            _split_numbered(expected),
            c.get("priority", ""),
            c.get("type") or c.get("case_type", ""),
            _format_refs(c.get("source_refs")),
            "是" if c.get("uncertain") else "",
        ]
        for ci, v in enumerate(values, 1):
            ws.cell(row=ri + 2, column=ci, value=v)
    _apply_style(ws, headers, len(cases), width_map=_DEFAULT_COL_WIDTH)


def merge_testcase_to_xlsx(manifest: BatchManifest) -> bytes:
    """First a merged `全量用例` sheet (all done units), then one sheet per unit.
    Empty → still produce a placeholder sheet so download never returns 0 bytes."""
    batch_dir = project_manager.batch_dir(
        manifest.project, manifest.kind, manifest.batch_name,
    )
    wb = Workbook()
    # remove default sheet; we add per-unit
    default = wb.active
    wb.remove(default)

    # 先收集所有 done 单元的用例
    unit_cases: list[tuple[BatchUnit, list[dict]]] = []  # (unit, cases)
    for unit in manifest.units:
        if unit.status != "done" or not unit.output_file:
            continue
        p = batch_dir / unit.output_file
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        cases = data.get("cases") if isinstance(data, dict) else None
        if not isinstance(cases, list):
            continue
        unit_cases.append((unit, cases))

    used_names: set[str] = {"全量用例"}
    if unit_cases:
        # 全量用例 sheet：所有模块合并，排在最前
        all_cases: list[dict] = []
        for unit, cases in unit_cases:
            for c in cases:
                # 用例缺 module 字段时回填单元名，保证全量表可按模块区分
                row = dict(c)
                if not row.get("module"):
                    row["module"] = unit.name
                all_cases.append(row)
        ws_all = wb.create_sheet(title="全量用例", index=0)
        _write_unit_sheet(ws_all, all_cases)

        # 分模块 sheet
        for unit, cases in unit_cases:
            sheet_name = _safe_sheet_name(unit.name or unit.unit_id, used_names)
            ws = wb.create_sheet(title=sheet_name)
            _write_unit_sheet(ws, cases)
    else:
        ws = wb.create_sheet(title="empty")
        ws.cell(row=1, column=1, value="（本批次暂无 done 状态的单元）")
        ws.cell(row=1, column=1).alignment = Alignment(horizontal="left", vertical="center")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.read()


_H1_LINE = re.compile(r"^(#+)\s+(.*)$")


def _rebase_md_headings(md: str) -> str:
    """Demote every heading by one level (# → ##, ## → ###, ...). Cap at 6.
    Lines without leading # are kept untouched."""
    out_lines: list[str] = []
    for line in (md or "").splitlines():
        m = _H1_LINE.match(line)
        if not m:
            out_lines.append(line)
            continue
        depth = len(m.group(1))
        new_depth = min(depth + 1, 6)
        out_lines.append("#" * new_depth + " " + m.group(2))
    return "\n".join(out_lines)


def merge_xmind_to_md(manifest: BatchManifest) -> str:
    """Wrap all unit MD files under `# <batch_name>`, each unit becomes `## ...`."""
    batch_dir = project_manager.batch_dir(
        manifest.project, manifest.kind, manifest.batch_name,
    )
    chunks: list[str] = [f"# {manifest.batch_name}", ""]
    for unit in manifest.units:
        if unit.status != "done" or not unit.output_file:
            continue
        p = batch_dir / unit.output_file
        if not p.exists():
            continue
        try:
            raw = p.read_text(encoding="utf-8").strip()
        except Exception:
            continue
        if not raw:
            continue
        # If unit MD already starts with `# <heading>`, demote everything by one;
        # otherwise prepend `## <unit_name>` as the unit root.
        if _H1_LINE.match(raw.splitlines()[0] if raw.splitlines() else ""):
            chunks.append(_rebase_md_headings(raw))
        else:
            chunks.append(f"## {unit.name}")
            chunks.append(raw)
        chunks.append("")
    if len(chunks) <= 2:
        chunks.append("（本批次暂无 done 状态的单元）")
    return "\n".join(chunks).strip() + "\n"


def build_batch_zip(manifest: BatchManifest) -> bytes:
    """Bundle every file in the batch folder into a zip (manifest + units)."""
    batch_dir = project_manager.batch_dir(
        manifest.project, manifest.kind, manifest.batch_name,
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(batch_dir.iterdir()):
            if not p.is_file():
                continue
            zf.write(p, arcname=p.name)
    buf.seek(0)
    return buf.read()
