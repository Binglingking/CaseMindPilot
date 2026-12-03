"""Vector store — one index per (project, namespace).

Prefers FAISS when available, falls back to a pure-NumPy cosine similarity
store so the app runs out-of-the-box on Windows / Python 3.12 where faiss
wheels may be unavailable.

扩展（PR1 起）：
  - StoredChunk 新增 namespace / version / metadata 字段，全部向后兼容加载
  - VectorStore 构造接受 namespace，默认 "chunks"
  - 其他 namespace 走 <project>.<namespace>.* 命名

DB 迁移（PR2 / P4）：
  - 元数据从 .meta.jsonl 迁移到 vector_chunks 表
  - FAISS / NumPy 向量二进制迁移到 vector_blobs 表（MySQL BLOB）
  - 文件读写降级为兜底（本地开发不配 MySQL 时仍可用）
"""
from __future__ import annotations

import io
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from sqlalchemy import delete, select

from backend.config import settings
from backend.core import embeddings as emb
from backend.db.models import Project, VectorBlob, VectorChunk
from backend.db.session import session_scope
from backend.core.timeutil import utc_iso_z

try:
    import faiss  # type: ignore
    _HAS_FAISS = True
except Exception:
    faiss = None  # type: ignore
    _HAS_FAISS = False


DEFAULT_NAMESPACE = "chunks"
INDEX_VERSION = "v1"
logger = logging.getLogger(__name__)


@dataclass
class StoredChunk:
    id: str
    text: str
    source: str
    index: int
    # --- 以下字段为 PR1 新增，全部带默认值，旧记录加载时自动补齐 ---
    namespace: str = DEFAULT_NAMESPACE
    version: str = INDEX_VERSION
    metadata: dict = field(default_factory=dict)
    # metadata 推荐键：
    #   module / type / doc_version / section / kp_id（namespace=knowledge_points 时必填）


def _ensure_project(session, project: str) -> None:
    if session.get(Project, project) is None:
        session.add(Project(project=project))
        session.flush()


class VectorStore:
    """Unified interface; internal backend is FAISS or NumPy.

    Parameters
    ----------
    project : str
        项目名。
    namespace : str
        索引命名空间。默认 "chunks" 沿用旧文件名；其他命名空间走
        <project>.<namespace>.* 新命名，与旧索引文件并存。
    """

    def __init__(self, project: str, namespace: str = DEFAULT_NAMESPACE):
        self.project = project
        self.namespace = namespace
        self.index_path, self.npy_path, self.meta_path = _paths(project, namespace)
        self._faiss_index = None             # faiss.Index when using faiss
        self._matrix: np.ndarray | None = None  # (N, D) when using numpy
        self._meta: list[StoredChunk] = []
        self._load()

    # ------------------------------------------------------------------
    # persistence
    # ------------------------------------------------------------------

    def _load(self):
        """加载向量索引 + 元数据。

        优先级：DB (vector_blobs + vector_chunks) > 磁盘文件。
        K8s 部署无 PVC，全靠 DB 侧；本地开发 DB 不可用时分文件兜底。
        """
        # -- 向量索引：优先 DB，fallback 磁盘 --
        self._faiss_index = None
        self._matrix = None
        try:
            with session_scope() as session:
                connection = session.connection()
                if (connection.dialect.name == "sqlite"
                        and not connection.connection.driver_connection.in_transaction):
                    connection.exec_driver_sql("BEGIN")
                rows = session.scalars(
                    select(VectorChunk)
                    .where(
                        VectorChunk.project == self.project,
                        VectorChunk.namespace == self.namespace,
                    )
                    .order_by(VectorChunk.row_index)
                ).all()
                blobs = {
                    row.backend: row.payload
                    for row in session.scalars(select(VectorBlob).where(
                        VectorBlob.project == self.project,
                        VectorBlob.namespace == self.namespace,
                        VectorBlob.backend.in_(("state", "npy", "faiss")),
                    ))
                }
            if rows or "state" in blobs:
                for row in rows:
                    self._meta.append(StoredChunk(
                        id=row.chunk_id,
                        text=row.text or "",
                        source=row.source or "",
                        index=row.chunk_index or 0,
                        namespace=row.namespace,
                        version=row.version or INDEX_VERSION,
                        metadata=row.metadata_ or {},
                    ))
                if rows:
                    if payload := blobs.get("npy"):
                        if payload.startswith(b"\x93NUMPY"):
                            self._matrix = np.load(io.BytesIO(payload), allow_pickle=False)
                        else:
                            self._matrix = np.frombuffer(payload, dtype="float32").reshape(len(rows), -1)
                    elif _HAS_FAISS and (payload := blobs.get("faiss")):
                        self._faiss_index = faiss.deserialize_index(np.frombuffer(payload, dtype=np.uint8))
                    if self._ntotal() != len(rows):
                        self._matrix = self._faiss_index = None
                        logger.warning("向量与片段不匹配，需要重建索引 [%s/%s]", self.project, self.namespace)
                return
        except Exception:
            logger.warning("读取数据库向量索引失败 [%s/%s]", self.project, self.namespace, exc_info=True)
            if self._meta:
                self._matrix = self._faiss_index = None
                return

        if _HAS_FAISS and self.index_path.exists():
            self._faiss_index = faiss.read_index(str(self.index_path))
        elif self.npy_path.exists():
            try:
                self._matrix = np.load(self.npy_path, allow_pickle=False)
            except (OSError, ValueError):
                self._matrix = None
        if self.meta_path.exists():
            for line in self.meta_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                data = json.loads(line)
                data.setdefault("namespace", self.namespace)
                data.setdefault("version", INDEX_VERSION)
                data.setdefault("metadata", {})
                known = {"id", "text", "source", "index", "namespace", "version", "metadata"}
                data = {k: v for k, v in data.items() if k in known}
                self._meta.append(StoredChunk(**data))
        if self._ntotal() != len(self._meta):
            self._matrix = self._faiss_index = None

    def _save(self):
        with session_scope() as session:
            self.persist(session)

    def persist(self, session) -> None:
        """Replace vectors and source metadata in the caller's transaction."""
        if self._ntotal() != len(self._meta):
            raise RuntimeError("向量与来源片段数量不一致")
        _ensure_project(session, self.project)
        session.execute(delete(VectorChunk).where(
            VectorChunk.project == self.project, VectorChunk.namespace == self.namespace,
        ))
        session.execute(delete(VectorBlob).where(
            VectorBlob.project == self.project, VectorBlob.namespace == self.namespace,
            VectorBlob.backend.in_(("state", "faiss", "npy")),
        ))
        payload = b""
        if self._ntotal():
            buf = io.BytesIO()
            np.save(buf, self._vectors(), allow_pickle=False)
            payload = buf.getvalue()
        backend = "npy" if payload else "state"
        session.add(VectorBlob(
            project=self.project, namespace=self.namespace, backend=backend,
            payload=payload or b"empty", updated_at=utc_iso_z(),
        ))
        session.add_all(VectorChunk(
            project=self.project, namespace=self.namespace, chunk_id=item.id, row_index=i,
            text=item.text, source=item.source, chunk_index=item.index,
            version=item.version, metadata_=item.metadata,
        ) for i, item in enumerate(self._meta))

    def _vectors(self) -> np.ndarray:
        if self._faiss_index is not None:
            return self._faiss_index.reconstruct_n(0, self._ntotal())
        return self._matrix

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def has_source(self, source: str) -> bool:
        return any(m.source == source for m in self._meta)

    def remove_source(self, source: str):
        self.remove_documents({source})

    def remove_documents(self, sources: set[str], *, persist: bool = True) -> None:
        keep_idx = [i for i, m in enumerate(self._meta)
                    if m.metadata.get("document_id", m.source) not in sources]
        if len(keep_idx) == len(self._meta):
            return
        remaining = [self._meta[i] for i in keep_idx]
        vectors = None
        if remaining:
            if self._ntotal() == len(self._meta):
                vectors = self._vectors()[keep_idx]
            else:
                vectors = emb.embed([c.text for c in remaining])
        self._meta = remaining
        self._faiss_index = None
        self._matrix = None
        if vectors is not None:
            self._init_index(vectors.shape[1])
            self._add_vectors(vectors)
        if persist:
            self._save()

    def add_chunks(self, chunks: list, metadata_fn=None, *, persist: bool = True) -> int:
        """向索引追加 chunks。

        Parameters
        ----------
        chunks : list
            由 chunker.chunk_text 产生的 Chunk（含 text / source / index）。
        metadata_fn : Optional[Callable[[Chunk], dict]]
            可选回调：对每个 Chunk 生成 metadata 字典。不提供则 metadata={}。
            用于在 KP / HybridRetriever 等场景挂载 module / type 等过滤维度。
        """
        if not chunks:
            return 0
        texts = [c.text for c in chunks]
        vecs = emb.embed(texts)
        if self._faiss_index is None and self._matrix is None:
            self._init_index(vecs.shape[1])
        self._add_vectors(vecs)
        base = len(self._meta)
        for i, c in enumerate(chunks):
            md = metadata_fn(c) if metadata_fn else {}
            document_id = md.get("document_id")
            self._meta.append(StoredChunk(
                id=f"{document_id or c.source}::{c.index}::{base+i}",
                text=c.text,
                source=c.source,
                index=c.index,
                namespace=self.namespace,
                version=INDEX_VERSION,
                metadata=md,
            ))
        if persist:
            self._save()
        return len(chunks)

    def search(self, query: str, top_k: int = 6) -> list[tuple[StoredChunk, float]]:
        total = self._ntotal()
        if total == 0 or top_k <= 0:
            return []
        if self._meta and self._meta[0].metadata.get("embedding_model") not in (None, settings.embedding_model):
            raise RuntimeError("索引使用了不同的向量模型，请重新构建项目记忆")
        vec = emb.embed([query])  # already L2-normalized
        k = min(top_k, total)
        dimension = self._faiss_index.d if self._faiss_index is not None else self._matrix.shape[1]
        if vec.shape[1] != dimension:
            raise RuntimeError("向量索引维度不一致，请重新构建项目记忆")

        if _HAS_FAISS and self._faiss_index is not None:
            scores, idxs = self._faiss_index.search(vec, k)
            scores, idxs = scores[0], idxs[0]
        else:
            # cosine == dot since both sides are normalized
            sims = (self._matrix @ vec[0]).astype("float32")
            idxs = np.argsort(-sims)[:k]
            scores = sims[idxs]

        out: list[tuple[StoredChunk, float]] = []
        for i, s in zip(idxs, scores):
            i = int(i)
            if i < 0 or i >= len(self._meta):
                continue
            out.append((self._meta[i], float(s)))
        return out

    def all_chunks(self) -> list[StoredChunk]:
        """返回索引内全量 StoredChunk 的只读引用（供 BM25 建索引、覆盖率计算用）。"""
        return list(self._meta)

    def stats(self) -> dict:
        sources = sorted({m.source for m in self._meta})
        return {
            "project": self.project,
            "namespace": self.namespace,
            "chunks": len(self._meta),
            "sources": sources,
            "vectors": self._ntotal(),
            "backend": "faiss" if _HAS_FAISS else "numpy",
        }

    def clear(self, *, persist: bool = True) -> None:
        """Clear the index. Persisting records the empty state over any legacy files."""
        self._meta = []
        self._faiss_index = None
        self._matrix = None
        if persist:
            self._save()

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _init_index(self, dim: int):
        if _HAS_FAISS:
            self._faiss_index = faiss.IndexFlatIP(dim)
        else:
            self._matrix = np.zeros((0, dim), dtype="float32")

    def _add_vectors(self, vecs: np.ndarray):
        if _HAS_FAISS and self._faiss_index is not None:
            self._faiss_index.add(vecs)
        else:
            if self._matrix is None:
                self._matrix = vecs.astype("float32")
            else:
                self._matrix = np.vstack([self._matrix, vecs.astype("float32")])

    def _ntotal(self) -> int:
        if _HAS_FAISS and self._faiss_index is not None:
            return int(self._faiss_index.ntotal)
        if self._matrix is not None:
            return int(self._matrix.shape[0])
        return 0


def _paths(project: str, namespace: str) -> tuple[Path, Path, Path]:
    """计算 (index_path, npy_path, meta_path) —— 默认 namespace 保留旧文件名。"""
    if namespace == DEFAULT_NAMESPACE:
        return (
            settings.vector_dir / f"{project}.faiss",
            settings.vector_dir / f"{project}.npy",
            settings.vector_dir / f"{project}.meta.jsonl",
        )
    return (
        settings.vector_dir / f"{project}.{namespace}.faiss",
        settings.vector_dir / f"{project}.{namespace}.npy",
        settings.vector_dir / f"{project}.{namespace}.meta.jsonl",
    )
