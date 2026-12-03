"""DEF-03 回归：虚拟上传目录的文档必须参与记忆构建与 RAG 检索。

旧行为：MemoryAgent.scan()/build() 只调 scan_many(roots) 走本地文件系统，
对 uploads://<项目> 返回 0 文件；通过 /api/folders/upload 进 DB 的文档
因此从未进入向量库，AI 问答检索不到。

修复后：两者都把 DB 上传文档纳入（元数据 + 内容），
且不影响本地目录的原有行为。
"""
from __future__ import annotations

import numpy as np
import pytest


@pytest.fixture
def fake_embed(monkeypatch):
    """打桩 embedding，避免测试加载真实模型。"""
    from backend.core import vector_store as vs_mod

    def _embed(texts):
        # 维度必须与真实编码器一致，否则向量库从 DB 重载时会被按 512 维 reshape 而失败
        out = np.zeros((len(texts), 512), dtype="float32")
        for i, t in enumerate(texts):
            for j, ch in enumerate(str(t)):
                out[i, j % 512] += (ord(ch) % 97) / 97.0
        # L2 归一化，与真实编码器行为一致
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return out / norms

    monkeypatch.setattr(vs_mod.emb, "embed", _embed)


def _seed_upload(project: str):
    from backend.services import document_store

    document_store.upload(project, "登录需求.md",
                          "# 登录需求\n密码长度 8~20 位\n账号不允许为空".encode("utf-8"))
    document_store.upload(project, "订单需求.txt", b"order must support cancel")


def _register_virtual(project: str, form: str = "uploads://"):
    from backend.core import folders as fs
    fs.add_folder(project, f"{form}{project}")


def test_scan_counts_virtual_uploaded_docs(tmp_settings):
    """scan() 必须把上传文档计入 file_count（旧行为为 0）。"""
    from backend.agents.memory_agent import MemoryAgent

    project = "DEF3Scan"
    _register_virtual(project)
    _seed_upload(project)

    result = MemoryAgent(project).scan()
    assert result["file_count"] >= 2, result
    names = {f["rel_path"] for files in result["files_by_root"].values() for f in files}
    assert "登录需求.md" in names
    assert "订单需求.txt" in names


def test_scan_recognizes_legacy_virtual_form(tmp_settings):
    """历史畸形路径（uploads:\ 加项目名）也应纳入。"""
    from backend.agents.memory_agent import MemoryAgent

    project = "DEF3Legacy"
    _register_virtual(project, form="uploads:\\")
    _seed_upload(project)

    result = MemoryAgent(project).scan()
    assert result["file_count"] >= 2, result


def test_build_indexes_virtual_docs_into_vector_store(tmp_settings, monkeypatch, fake_embed):
    """build() 应把上传文档写入向量库，使 RAG 可检索。"""
    from backend.agents import memory_agent as ma
    from backend.core.vector_store import VectorStore

    project = "DEF3Build"
    _register_virtual(project)
    _seed_upload(project)

    # 打桩文档摘要 LLM（避免真实调用）
    monkeypatch.setattr(ma, "_summarize_doc", lambda sf, text, cfg: f"# {sf.rel_path}\n\nsummarized")
    monkeypatch.setattr(ma, "chat", lambda messages, cfg, **kw: "# memory\n\nmerged")

    result = ma.MemoryAgent(project).build(llm_cfg=ma.LLMConfig())
    assert len(result["added"]) >= 2, result

    store = VectorStore(project)
    sources = store.stats()["sources"]
    assert "登录需求.md" in sources, sources
    assert "订单需求.txt" in sources, sources


def test_build_then_query_retrieves_virtual_doc(tmp_settings, monkeypatch, fake_embed):
    """端到端：上传 -> build -> 向量检索命中该文档。"""
    from backend.agents import memory_agent as ma
    from backend.agents.query_agent import QueryAgent
    from backend.core.llm import LLMConfig

    project = "DEF3Query"
    _register_virtual(project)
    _seed_upload(project)
    monkeypatch.setattr(ma, "_summarize_doc", lambda sf, text, cfg: f"# {sf.rel_path}\n\nsummarized")
    monkeypatch.setattr(ma, "chat", lambda messages, cfg, **kw: "# memory\n\nmerged")
    ma.MemoryAgent(project).build(llm_cfg=LLMConfig())

    hits = QueryAgent(project)._retrieve("密码长度", top_k=5)
    sources = {h.source if hasattr(h, "source") else h[0].source for h in hits}
    assert sources, f"no retrieval hits: {hits}"
    assert any("\u767b\u5f55" in s or "\u5bc6\u7801" in s for s in sources), sources


def test_build_keeps_local_folder_behavior(tmp_settings, monkeypatch, fake_embed, tmp_path):
    """本地目录行为不变：仍能正常索引本地文件。"""
    from backend.agents import memory_agent as ma
    from backend.core import folders as fs

    project = "DEF3Local"
    local = tmp_path / "docs"
    local.mkdir(exist_ok=True)
    (local / "本地需求.md").write_text("# 本地\n内容", encoding="utf-8")
    fs.add_folder(project, str(local))
    monkeypatch.setattr(ma, "_summarize_doc", lambda sf, text, cfg: f"# {sf.rel_path}\n\nsummarized")
    monkeypatch.setattr(ma, "chat", lambda messages, cfg, **kw: "# memory\n\nmerged")

    result = ma.MemoryAgent(project).build(llm_cfg=ma.LLMConfig())
    assert len(result["added"]) == 1, result
