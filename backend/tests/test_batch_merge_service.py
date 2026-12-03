"""batch_merge_service tests — Excel multi-sheet + XMind MD rebase."""
from __future__ import annotations

import io
import json
import zipfile

from openpyxl import load_workbook

from backend.core.project import project_manager
from backend.schemas.batch import BatchUnit
from backend.services import batch_merge_service, batch_service


PROJECT = "demo"


def _create_done_batch(tmp_settings, kind, unit_payloads):
    units = []
    for uid, name, _ in unit_payloads:
        units.append(BatchUnit(unit_id=uid, name=name))
    m = batch_service.create_batch(PROJECT, kind, f"{kind} merge test", units)
    bdir = project_manager.batch_dir(PROJECT, kind, m.batch_name)
    for (uid, name, payload), u in zip(unit_payloads, m.units):
        fname = batch_service.unit_filename(u, kind)
        target = bdir / fname
        if kind == "testcase":
            target.write_text(
                json.dumps({"unit_id": uid, "unit_name": name, "cases": payload},
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        else:
            target.write_text(payload, encoding="utf-8")
        batch_service.update_unit(m, uid, status="done", output_file=fname,
                                  case_count=len(payload) if kind == "testcase" else 0)
    batch_service.recompute_batch_status(m)
    batch_service.save_manifest(m)
    return m


def test_merge_testcase_creates_sheet_per_unit(tmp_settings):
    cases_a = [{"name": "case 1", "module": "登录", "steps": ["s1"], "expected": ["e1"]}]
    cases_b = [{"name": "case 2", "module": "注册", "steps": ["s2"], "expected": ["e2"]}]
    m = _create_done_batch(tmp_settings, "testcase", [
        ("login", "登录", cases_a),
        ("register", "注册", cases_b),
    ])
    data = batch_merge_service.merge_testcase_to_xlsx(m)
    wb = load_workbook(io.BytesIO(data))
    titles = wb.sheetnames
    assert any("登录" in t for t in titles)
    assert any("注册" in t for t in titles)


def test_merge_testcase_includes_full_sheet_first(tmp_settings):
    """bug单#5：首位是「全量用例」sheet（所有模块合并），分模块 sheet 保留。"""
    cases_a = [{"name": "case 1", "module": "登录", "steps": ["s1"], "expected": ["e1"]}]
    cases_b = [{"name": "case 2", "steps": ["s2"], "expected": ["e2"]}]  # 无 module → 回填单元名
    m = _create_done_batch(tmp_settings, "testcase", [
        ("login", "登录", cases_a),
        ("register", "注册", cases_b),
    ])
    data = batch_merge_service.merge_testcase_to_xlsx(m)
    wb = load_workbook(io.BytesIO(data))
    # 首位是全量用例
    assert wb.sheetnames[0] == "全量用例"
    # 分模块 sheet 保留
    assert "登录" in wb.sheetnames and "注册" in wb.sheetnames
    ws = wb["全量用例"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 2, "全量 sheet 应含所有模块的用例"
    # 序号跨模块连续
    assert [r[0] for r in rows] == [1, 2]
    # 缺 module 的用例被回填为单元名（第3列=模块）
    assert rows[0][2] == "登录"
    assert rows[1][2] == "注册"


def test_merge_xmind_rebases_headings(tmp_settings):
    md_a = "# 登录\n- 用户名\n- 密码\n"
    md_b = "# 注册\n- 邮箱\n"
    m = _create_done_batch(tmp_settings, "xmind", [
        ("login", "登录", md_a),
        ("register", "注册", md_b),
    ])
    out = batch_merge_service.merge_xmind_to_md(m)
    lines = out.splitlines()
    # exactly one top-level heading, which is the batch_name
    h1 = [l for l in lines if l.startswith("# ") and not l.startswith("## ")]
    assert len(h1) == 1
    assert h1[0] == f"# {m.batch_name}"
    # original `# 登录` demoted to `## 登录`
    assert "## 登录" in out
    assert "## 注册" in out


def test_merge_xmind_handles_no_h1_unit(tmp_settings):
    md = "- root\n  - leaf\n"
    m = _create_done_batch(tmp_settings, "xmind", [("only", "唯一", md)])
    out = batch_merge_service.merge_xmind_to_md(m)
    assert "## 唯一" in out
    assert "- root" in out


def test_build_zip_includes_manifest_and_units(tmp_settings):
    cases = [{"name": "c", "module": "m", "steps": ["s"], "expected": ["e"]}]
    m = _create_done_batch(tmp_settings, "testcase", [("a", "AA", cases)])
    blob = batch_merge_service.build_batch_zip(m)
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    assert "manifest.json" in names
    assert any(n.startswith("a__") for n in names)


def test_merge_skips_non_done_units(tmp_settings):
    cases = [{"name": "c", "module": "m", "steps": ["s"], "expected": ["e"]}]
    m = _create_done_batch(tmp_settings, "testcase", [("a", "A", cases)])
    # add pending unit
    m.units.append(BatchUnit(unit_id="b", name="B", status="pending"))
    batch_service.save_manifest(m)
    data = batch_merge_service.merge_testcase_to_xlsx(m)
    wb = load_workbook(io.BytesIO(data))
    # only the done unit's sheet present
    assert len([t for t in wb.sheetnames if "B" in t and t != "A"]) == 0
