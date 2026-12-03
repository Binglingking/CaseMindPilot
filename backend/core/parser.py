"""Document parsers: txt / md / docx / pdf."""
from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfReader
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph


SUPPORTED_EXTS = {".txt", ".md", ".markdown", ".pdf", ".docx"}
TEXT_EXTS = {".txt", ".md", ".markdown"}


def parse_file(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in TEXT_EXTS:
        return _decode_text(path.read_bytes())
    if suffix == ".pdf":
        return _parse_pdf(path)
    if suffix == ".docx":
        return _parse_docx(path)
    raise ValueError(f"Unsupported file type: {suffix}")


def parse_bytes(filename: str, data: bytes) -> str:
    """从字节流解析文档（上传文档存于数据库，没有本地路径）。

    与 ``parse_file`` 同等能力：文本直接解码，pdf/docx 交给同一套解析器。
    """
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT_EXTS:
        return _decode_text(data)
    if suffix == ".pdf":
        return _parse_pdf(io.BytesIO(data))
    if suffix == ".docx":
        return _parse_docx(io.BytesIO(data))
    raise ValueError(f"Unsupported file type: {suffix}")


def _parse_pdf(source) -> str:
    reader = PdfReader(str(source) if isinstance(source, Path) else source)
    pages: list[str] = []
    readable = 0
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        text = text.strip()
        readable += bool(text)
        pages.append(f"[Page {i+1}]\n" + (text or "[此页未提取到文本，可能需要 OCR]"))
    if not readable:
        raise ValueError("PDF 无可提取文本，请先进行 OCR 或上传可搜索版本")
    return "\n\n".join(pages)


def _parse_docx(source) -> str:
    doc = Document(str(source) if isinstance(source, Path) else source)
    blocks: list[str] = []
    table_number = 0
    for item in doc.iter_inner_content():
        if isinstance(item, Paragraph):
            if item.text.strip():
                blocks.append(item.text)
        elif isinstance(item, Table):
            table_number += 1
            for row_number, row in enumerate(item.rows, 1):
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    blocks.append(f"[Table {table_number}, Row {row_number}] " + " | ".join(cells))
    return "\n".join(blocks)


def _decode_text(data: bytes) -> str:
    try:
        value = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        value = data.decode("gb18030")
    return value.replace("\r\n", "\n").replace("\r", "\n")
