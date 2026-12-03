"""DEF-03 配套：parse_bytes 与本地 parse_file 能力一致。"""
from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.parser import parse_bytes, parse_file


@pytest.mark.parametrize("text", ["# 标题\n正文", "plain text"])
def test_parse_bytes_markdown_matches_file(tmp_path, text):
    p = tmp_path / "a.md"
    p.write_text(text, encoding="utf-8")
    assert parse_bytes("a.md", text.encode("utf-8")) == parse_file(p)


def test_parse_bytes_txt():
    assert parse_bytes("a.txt", b"hello world") == "hello world"


def test_parse_bytes_docx_matches_file(tmp_path):
    docx = pytest.importorskip("docx")
    d = docx.Document()
    d.add_paragraph("需求一")
    d.add_paragraph("需求二")
    p = tmp_path / "a.docx"
    d.save(str(p))
    assert parse_bytes("a.docx", p.read_bytes()) == parse_file(p)


def test_parse_bytes_pdf_matches_file(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    # 无文本层的 PDF 必须提示 OCR，不能当作成功解析。
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    p = tmp_path / "a.pdf"
    with open(p, "wb") as f:
        w.write(f)
    with pytest.raises(ValueError, match="OCR"):
        parse_bytes("a.pdf", p.read_bytes())
    with pytest.raises(ValueError, match="OCR"):
        parse_file(p)


def test_parse_bytes_rejects_unsupported():
    with pytest.raises(ValueError):
        parse_bytes("a.xlsx", b"whatever")
