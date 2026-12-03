import json
from zipfile import ZipFile

import numpy as np
import pytest
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from sqlalchemy import select

from backend.agents import memory_agent, query_agent
from backend.agents.knowledge_extractor import KnowledgeExtractor
from backend.core import folders, kp_store, parser, vector_store
from backend.core.chunker import Chunk
from backend.core.file_index import load_index
from backend.core.hybrid_retriever import HybridRetriever
from backend.core.legacy.column_mapper import auto_map
from backend.core.legacy.excel_parser import parse_excel
from backend.core.legacy.xmind_parser import parse_xmind
from backend.core.llm import LLMConfig
from backend.core.project import project_manager
from backend.db.models import MemoryVersion
from backend.db.session import session_scope
from backend.services import build_log_service, feedback_service, folder_service, memory_service
from backend.services import memory_version_service as versions


PROJECT = "reliability"


@pytest.fixture
def local_models(tmp_settings, monkeypatch):
    project_manager.create(PROJECT)
    monkeypatch.setattr(vector_store.emb, "embed", lambda texts: np.tile(
        np.array([[1, 0]], dtype=np.float32), (len(texts), 1),
    ))
    monkeypatch.setattr(memory_agent, "_summarize_doc", lambda _file, contents, _cfg: contents)
    monkeypatch.setattr(memory_agent, "chat", lambda messages, **_: messages[1]["content"])
    return tmp_settings


def indexed_text():
    return {chunk.text for chunk in vector_store.VectorStore(PROJECT).all_chunks()}


def test_equal_size_upload_and_historical_reupload(local_models):
    folder_service.upload_files(PROJECT, [("spec.md", b"first")])
    assert memory_service.build(PROJECT, LLMConfig())["status"] == "completed"
    folder_service.upload_files(PROJECT, [("spec.md", b"later")])
    assert len(memory_service.build(PROJECT, LLMConfig())["updated"]) == 1
    assert indexed_text() == {"later"}
    info = folder_service.list_files_of_folder(PROJECT, f"uploads://{PROJECT}")
    assert info["count"] == 1
    assert folder_service.read_requirement_document(PROJECT, info["files"][0]["abs_path"]) == "later"
    folder_service.upload_files(PROJECT, [("spec.md", b"first")])
    memory_service.build(PROJECT, LLMConfig())
    assert indexed_text() == {"first"}


def test_same_basenames_remain_separate_and_removal_is_scoped(local_models):
    for name in ("one", "two"):
        folder = local_models / name
        folder.mkdir()
        folders.add_folder(PROJECT, str(folder))
        (folder / "shared.md").write_text(name, encoding="utf-8")
    memory_service.build(PROJECT, LLMConfig())
    chunks = vector_store.VectorStore(PROJECT).all_chunks()
    assert {c.text for c in chunks} == {"one", "two"}
    assert len({c.metadata["document_id"] for c in chunks}) == 2
    (local_models / "one" / "shared.md").unlink()
    memory_service.build(PROJECT, LLMConfig())
    assert indexed_text() == {"two"}


@pytest.mark.parametrize("failure", ["summary", "publication", "cancelled"])
def test_failed_or_cancelled_build_keeps_the_previous_publication(local_models, monkeypatch, failure):
    folder = local_models / "requirements"
    folder.mkdir()
    folders.add_folder(PROJECT, str(folder))
    file = folder / "doc.md"
    file.write_text("original", encoding="utf-8")
    first = memory_service.build(PROJECT, LLMConfig())
    baseline_md = versions.read_current(PROJECT)
    old_hash = next(iter(load_index(PROJECT).files.values())).hash
    file.write_text("replacement", encoding="utf-8")

    def fail(*_args, **_kwargs):
        raise RuntimeError("simulated failure")

    if failure == "summary":
        monkeypatch.setattr(memory_agent, "_summarize_doc", fail)
    elif failure == "publication":
        monkeypatch.setattr(versions, "record_version", fail)
    else:
        def cancel(_file, text, _cfg):
            memory_agent.controller_manager.get(PROJECT).cancel()
            return text
        monkeypatch.setattr(memory_agent, "_summarize_doc", cancel)

    if failure == "cancelled":
        assert memory_service.build(PROJECT, LLMConfig(), rebuild_all=True)["status"] == "cancelled"
    else:
        with pytest.raises(RuntimeError, match="simulated failure"):
            memory_service.build(PROJECT, LLMConfig(), rebuild_all=True)
    assert indexed_text() == {"original"}
    assert next(iter(load_index(PROJECT).files.values())).hash == old_hash
    assert versions.read_current(PROJECT) == baseline_md
    assert [v["id"] for v in versions.list_versions(PROJECT)] == [first["version_id"]]
    assert build_log_service.list_builds(PROJECT)[0]["status"] == (
        "cancelled" if failure == "cancelled" else "error"
    )


def test_summary_restore_is_consistent_and_does_not_claim_to_restore_vectors(local_models):
    folder_service.upload_files(PROJECT, [("spec.md", b"first")])
    old = memory_service.build(PROJECT, LLMConfig())
    baseline = versions.read_current(PROJECT)
    folder_service.upload_files(PROJECT, [("spec.md", b"later")])
    memory_service.build(PROJECT, LLMConfig())
    result = versions.restore_version(PROJECT, old["version_id"])
    assert result["ok"] and result["scope"] == "summary"
    assert versions.read_current(PROJECT) == baseline
    assert (project_manager.mem_dir(PROJECT) / "memory.md").read_text(encoding="utf-8") == baseline[0]
    with session_scope() as session:
        current = list(session.scalars(select(MemoryVersion.version_id).where(MemoryVersion.is_current)))
    assert current == [old["version_id"]]
    assert indexed_text() == {"later"}


def test_bm25_reloads_when_documents_change_without_a_count_change(local_models):
    store = vector_store.VectorStore(PROJECT)
    store.add_chunks([Chunk(text, text, 0) for text in ("orchid", "rose", "violet", "lavender")])
    hit = HybridRetriever(PROJECT).search("orchid", mode="bm25")
    assert [item.chunk.text for item in hit] == ["orchid"]
    store.remove_source("orchid")
    store.add_chunks([Chunk("cactus", "cactus", 0)])
    assert HybridRetriever(PROJECT).search("orchid", mode="bm25") == []
    assert HybridRetriever(PROJECT).search("cactus", mode="bm25")[0].chunk.text == "cactus"


def test_unverified_knowledge_is_not_published(tmp_settings, monkeypatch):
    from backend.agents import knowledge_extractor

    monkeypatch.setattr(knowledge_extractor._llm_mod, "chat", lambda **_: json.dumps({"items": [{
        "type": "business_rule", "module": "审批", "content": "审批阈值为 900", "evidence": "阈值为 900",
    }]}))
    with pytest.raises(RuntimeError, match="原文"):
        KnowledgeExtractor(PROJECT).prepare_incremental(
            [("spec.md", "v1", [Chunk("审批阈值为 200", "spec.md", 0)])],
            LLMConfig(), {"spec.md"}, strict=True,
        )
    assert kp_store.load_all(PROJECT) == []


def test_qa_does_not_stream_unverified_text(tmp_settings, monkeypatch):
    agent = query_agent.QueryAgent(PROJECT)
    chunk = vector_store.StoredChunk(id="1", source="spec.md", index=0, text="审批阈值为 200")
    monkeypatch.setattr(agent, "_retrieve", lambda *_: [(chunk, 0.9)])
    claims = {"items": [{"source_id": "S1", "quote": "审批阈值为 900"},
                        {"source_id": "S99", "quote": "审批阈值为 200"},
                        {"source_id": "S1", "quote": "审批阈值为 200"}]}
    monkeypatch.setattr(query_agent, "chat_stream", lambda *_args, **_kwargs: iter([
        ("answer", json.dumps(claims)), ("done", ""),
    ]))
    events = []
    result = agent.run("审批阈值？", "qa", LLMConfig(), stream_callback=lambda *event: events.append(event))
    assert result["grounding_status"] == "verified_excerpt"
    assert [s["text"] for s in result["sources"]] == ["审批阈值为 200"]
    assert events == [("answer", result["answer"])]
    assert "900" not in result["answer"] and "S99" not in result["answer"]


def test_word_order_and_scanned_pdf_are_visible(tmp_path):
    word = Document()
    word.add_paragraph("before")
    word.add_table(rows=1, cols=2).cell(0, 1).text = "threshold"
    word.add_paragraph("after")
    path = tmp_path / "spec.docx"
    word.save(path)
    lines = parser.parse_file(path).splitlines()
    assert lines == ["before", "[Table 1, Row 1]  | threshold", "after"]
    pdf = PdfWriter()
    pdf.add_blank_page(200, 200)
    empty = tmp_path / "scan.pdf"
    pdf.write(empty)
    with pytest.raises(ValueError, match="OCR"):
        parser.parse_file(empty)


def test_excel_sheets_and_xmind_sibling_ids(tmp_path):
    headers = ["用例名称", "用例步骤", "预期结果"]
    workbook = Workbook()
    for sheet in (workbook.active, workbook.create_sheet()):
        sheet.append(headers)
        sheet.append(["case", "1. a\n2. b\n3. c", "1. x\n3. z"])
    path = tmp_path / "cases.xlsx"
    workbook.save(path)
    cases, sheets, warnings = parse_excel(path, auto_map(headers))
    assert len({case.case_id for case in cases}) == 2
    assert [case.source_sheet for case in cases] == sheets
    assert [s.expected for s in cases[0].steps] == ["x", "", "z"]
    assert {w.sheet for w in warnings} == set(sheets)

    mindmap = tmp_path / "cases.xmind"
    with ZipFile(mindmap, "w") as archive:
        archive.writestr("content.json", json.dumps([
            {"title": "first", "rootTopic": {"title": "root", "children": {
                "attached": [{"title": "same"}, {"title": "same"}],
            }}},
            {"title": "second", "rootTopic": {"title": "other"}},
        ]))
    tree = parse_xmind(mindmap)
    assert len(tree.nodes) == len(tree.by_id())
    assert {node.source_sheet for node in tree.leaves()} == {"first", "second"}


def test_latest_negative_feedback_excludes_the_old_sample(tmp_settings):
    kwargs = {"target_type": "case", "target_id": "case1", "pipeline_id": "p", "module": "审批"}
    feedback_service.submit(PROJECT, kind="up", snapshot={"title": "old"}, **kwargs)
    feedback_service.submit(PROJECT, kind="down", **kwargs)
    assert feedback_service.select_positive_examples(PROJECT, module="审批") == []
    feedback_service.submit(PROJECT, kind="edit", snapshot={"title": "confirmed"}, **kwargs)
    assert feedback_service.select_positive_examples(PROJECT, module="审批") == [{"title": "confirmed"}]
