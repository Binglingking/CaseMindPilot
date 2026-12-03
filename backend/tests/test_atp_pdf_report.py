"""AITestPilot 修复清单 #12 回归：PDF 报告中文乱码。

覆盖：
  - _render_pdf：有中文字体 → 产出可解析的 PDF，pypdf 提取文本含中文
    （旧实现手写字节流只用 Helvetica，中文必然乱码/丢字）
  - _render_pdf：找不到中文字体 → 返回 None（不产出必乱码的 PDF，bug单#21 口径）
  - _generate_report：无字体 → 报告行 pdf_url 为空、不落 pdf 文件；HTML 报告不受影响
"""
from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace

import pytest

from backend.core.fonts import find_chinese_font

_HAS_CHINESE_FONT = find_chinese_font() is not None

# 真实字体路径的测试按本机是否有中文字体跳过；降级路径（无字体）的测试永远执行
needs_font = pytest.mark.skipif(
    not _HAS_CHINESE_FONT,
    reason="本机无中文字体：真实字体路径无法验证（降级路径测试不受影响）",
)


def _make_runner(tmp_path):
    """DBBackgroundRunner 实例（worker 构造轻量，不触发 playwright）。"""
    from backend.aitestpilot.db_executor import DBBackgroundRunner
    return DBBackgroundRunner(artifacts_dir=tmp_path)


def _fake_run(name: str = "登录链路冒烟") -> SimpleNamespace:
    import json
    return SimpleNamespace(
        name=name,
        summary_json=json.dumps({"total": 2, "passed": 1, "failed": 1, "skipped": 1, "pass_rate": 50}),
    )


def _fake_results() -> list[SimpleNamespace]:
    import json
    return [
        SimpleNamespace(
            case_id="case-abc123", status="FAILED", duration_ms=1234,
            ai_diagnosis_json=json.dumps({"root_cause": "断言失败：预期跳转到首页"}),
        ),
        SimpleNamespace(
            case_id="case-def456", status="PASSED", duration_ms=890,
            ai_diagnosis_json="{}",
        ),
    ]


def _fake_bugs() -> list[SimpleNamespace]:
    return [SimpleNamespace(title="登录后未跳转", description="提交后仍停留在登录页")]


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "".join(page.extract_text() or "" for page in reader.pages)


# ---------- _render_pdf：真实字体路径 ----------

@needs_font
def test_render_pdf_contains_chinese_text(tmp_path):
    """fpdf2 + 中文字体产出的 PDF 能被 pypdf 提取出中文（不是 Helvetica 乱码）。"""
    runner = _make_runner(tmp_path)
    pdf_bytes = runner._render_pdf(_fake_run(), _fake_results(), _fake_bugs(), {})
    assert pdf_bytes is not None
    assert pdf_bytes.startswith(b"%PDF")

    # 提取文本按空格/换行归一后断言关键中文片段
    text = _extract_pdf_text(pdf_bytes).replace(" ", "").replace("\n", "")
    assert "质量报告" in text
    assert "通过率" in text
    assert "未执行" in text  # skipped 计数入报告
    assert "断言失败" in text  # 诊断 root_cause
    assert "登录后未跳转" in text  # Bug 草稿标题


# ---------- _render_pdf：无字体降级 ----------

def test_render_pdf_without_font_returns_none(tmp_path, monkeypatch):
    """找不到中文字体 → 返回 None，不产出必乱码的 PDF（bug单#21 口径）。"""
    import backend.core.fonts as fonts_mod
    monkeypatch.setattr(fonts_mod, "find_chinese_font", lambda: None)

    runner = _make_runner(tmp_path)
    assert runner._render_pdf(_fake_run(), _fake_results(), [], {}) is None


# ---------- _generate_report：无字体路径不落 pdf ----------

@pytest.fixture
def atp_session_factory(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool
    from backend.db import engine as atp_engine
    from backend.db.models_atp import ATPBase

    eng = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    factory = async_sessionmaker(eng, expire_on_commit=False)
    monkeypatch.setattr(atp_engine, "async_session_factory", factory)

    async def _create():
        async with eng.begin() as conn:
            await conn.run_sync(ATPBase.metadata.create_all)
    asyncio.run(_create())
    return factory


def test_generate_report_without_font_skips_pdf(atp_session_factory, monkeypatch, tmp_path):
    """无中文字体时：报告行照建、pdf_url 为空、不落 pdf 文件；HTML 主报告不受影响。"""
    import json

    import backend.core.fonts as fonts_mod
    from sqlalchemy import select

    import backend.aitestpilot.db_executor as atp_db_executor
    from backend.db.models_atp import Report, TestResult, TestRun

    monkeypatch.setattr(fonts_mod, "find_chinese_font", lambda: None)
    # 报告文件改写到 tmp_path，不污染真实 outputs 目录
    monkeypatch.setattr(atp_db_executor, "REPORT_DIR", tmp_path)

    async def _seed():
        async with atp_session_factory() as s:
            s.add(TestRun(
                id="r-pdf", project_id="p1", name="登录链路冒烟",
                status="FAILED",
                summary_json=json.dumps(
                    {"total": 1, "passed": 0, "failed": 1, "skipped": 0, "pass_rate": 0}),
                created_at="2026-01-01",
            ))
            s.add(TestResult(
                id="res1", run_id="r-pdf", case_id="case-abc123",
                status="FAILED", duration_ms=1234,
                ai_diagnosis_json=json.dumps({"root_cause": "断言失败"}),
            ))
            await s.commit()
    asyncio.run(_seed())

    runner = _make_runner(tmp_path)

    async def _run_report():
        # 请求与查库同一事件循环（#6/#9 固化教训）
        async with atp_session_factory() as s:
            run = (await s.execute(select(TestRun).where(TestRun.id == "r-pdf"))).scalar_one()
            results = list((await s.execute(select(TestResult))).scalars())
            await runner._generate_report(s, run, results, [])
            return list((await s.execute(select(Report))).scalars())
    reports = asyncio.run(_run_report())

    assert len(reports) == 1
    assert reports[0].pdf_url == ""  # 无字体不写 pdf_url（前端条件渲染天然兼容）
    assert reports[0].html_url  # HTML 报告始终为主
    assert not list(tmp_path.glob("*.pdf"))
    assert list(tmp_path.glob("*.html"))
