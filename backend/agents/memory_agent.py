"""Incrementally prepare documents, search indexes and knowledge before publication."""
from __future__ import annotations

import hashlib
import os
import re
import time
from datetime import datetime
from pathlib import Path

from backend.agents.base import AgentBase, load_prompt
from backend.agents.memory_progress_tracker import controller_manager
from backend.config import settings
from backend.core import folders as folders_store
from backend.core.chunker import chunk_text
from backend.core.file_index import FileIndex, IndexEntry, load_index, replace_index
from backend.core.file_scanner import ScannedFile, hash_file, scan_many
from backend.core.llm import LLMConfig, chat
from backend.core.parser import parse_file
from backend.core.project import project_manager
from backend.core.timeutil import utc_iso_z
from backend.core.vector_store import VectorStore
from backend.db.models import PerDocSummary
from backend.db.session import session_scope
from backend.services import memory_version_service
from backend.services.memory_file_store import read_per_doc


PER_DOC_DIR = "per_doc"


class _BuildCancelled(Exception):
    pass


def _virtual_docs(project: str) -> list[dict]:
    """读取项目下虚拟上传目录（uploads://<project>）的文档元数据。

    这些文档存在数据库而非本地磁盘，本地文件扫描器
    看不到它们，因此需要单独纳入记忆构建。
    """
    from backend.services import document_store
    return document_store.list_current_docs(project)


def _hash_virtual_doc(project: str, sf: ScannedFile) -> str:
    """虚拟文档的稳定哈希：优先用 DB 中的 doc_id（内容 sha256），否则现算。

    这样同一份上传内容重复构建不会被误判为变更，也能复用 per_doc 摘要缓存。
    """
    if sf.doc_id:
        return sf.doc_id
    from backend.services import document_store

    content = document_store.read(project, sf.doc_id) or b""
    return hashlib.sha256(content).hexdigest()


def _load_virtual_doc_text(project: str, doc: dict) -> str:
    """从 DB 读取上传文档并解析为文本。"""
    from backend.services import document_store
    from backend.core.parser import parse_bytes

    filename = doc.get("filename") or ""
    content = document_store.read(project, doc.get("doc_id") or "")
    if not content:
        return ""
    return parse_bytes(filename, content)


def _memory_md_path(project: str) -> Path:
    return project_manager.mem_dir(project) / "memory.md"


def _memory_prompt_path(project: str) -> Path:
    return project_manager.mem_dir(project) / "memory_prompt.txt"


class MemoryAgent(AgentBase):
    name = "memory"

    # ------------------------------------------------------------------
    # public
    # ------------------------------------------------------------------

    def scan(self) -> dict:
        """Return what would be scanned — dry-run, no index writes.

        包含两类来源：本地目录文件，以及存在数据库里的虚拟上传文档
        （``uploads://<项目>``，K8s 下无本地磁盘）。
        """
        roots = folders_store.list_folders(self.project)
        files = scan_many(roots)
        virtual_files = self._scan_virtual_docs(roots)
        all_files = list(files) + virtual_files
        by_root: dict[str, list[dict]] = {r: [] for r in roots}
        for f in all_files:
            by_root.setdefault(f.root, []).append({
                "path": f.path, "rel_path": f.rel_path,
                "size": f.size, "mtime": f.mtime,
                "virtual": f.virtual,
            })
        return {
            "folders": roots,
            "file_count": len(all_files),
            "files_by_root": by_root,
        }

    def _scan_virtual_docs(self, roots: list[str]) -> list[ScannedFile]:
        """把虚拟上传目录里的文档转成 ScannedFile（仅取元数据）。"""
        out: list[ScannedFile] = []
        for root in roots:
            if not folders_store.is_virtual_path(root):
                continue
            if folders_store.virtual_project(root) != self.project:
                raise ValueError("上传目录与项目不匹配")
            for doc in _virtual_docs(self.project):
                filename = doc.get("filename") or ""
                if not filename:
                    continue
                vpath = f"{root}/{filename}"
                out.append(ScannedFile(
                    path=vpath,
                    rel_path=filename,
                    root=root,
                    size=int(doc.get("size", 0) or 0),
                    mtime=datetime.fromisoformat(doc["uploaded_at"].replace("Z", "+00:00")).timestamp(),
                    virtual=True,
                    doc_id=str(doc.get("doc_id") or ""),
                ))
        return out

    def build(self, llm_cfg: LLMConfig, force_files: list[str] | None = None,
              rebuild_all: bool = False, incremental: bool = True) -> dict:
        """Prepare a corpus off to the side, then publish its database state together."""
        with memory_version_service.memory_write_lock(self.project, blocking=False):
            return self._build(llm_cfg, force_files, rebuild_all, incremental)

    def _build(self, llm_cfg, force_files, rebuild_all, incremental) -> dict:
        from backend.api.routes_settings import get_runtime_features
        from backend.agents.knowledge_extractor import KnowledgeExtractor
        from backend.core import kp_store

        controller = controller_manager.get_or_create(self.project)
        controller.start(total_files=0)
        added, updated, skipped, removed = [], [], [], []
        log = []
        result = {"project": self.project, "added": added, "updated": updated,
                  "skipped": skipped, "removed": removed, "log": log}
        try:
            revision = memory_version_service.current_revision(self.project)
            roots = folders_store.list_folders(self.project)
            if not roots:
                raise ValueError("请至少配置一个资料目录")
            unavailable = [root for root in roots if not folders_store.is_virtual_path(root)
                           and not Path(root).is_dir()]
            if unavailable:
                raise ValueError("资料目录不可访问：" + "、".join(unavailable))
            scanned = scan_many(roots) + self._scan_virtual_docs(roots)
            scanned_map = {sf.path: sf for sf in scanned}
            result["roots"] = roots
            controller.update_progress(step=1, step_name="扫描文件夹", total_files=len(scanned))

            previous = load_index(self.project)
            store = VectorStore(self.project)
            chunks = store.all_chunks()
            reindex = rebuild_all or (bool(previous.files) and not chunks)
            reindex |= any(chunk.metadata.get("embedding_model") != settings.embedding_model
                           or chunk.metadata.get("parser_revision") != 2 for chunk in chunks)
            reindex |= store.stats()["vectors"] != len(chunks)
            if reindex:
                store.clear(persist=False)
            indexed_ids = {chunk.metadata.get("document_id") for chunk in store.all_chunks()}
            force_set = {str(p) if folders_store.is_virtual_path(p) else str(Path(p).resolve())
                         for p in (force_files or [])}
            staged_idx = FileIndex()
            staged_summaries: dict[str, str] = {}
            summaries: list[str] = []
            replacements = []
            removed.extend(path for path in previous.files if path not in scanned_map)
            obsolete_ids = {_document_id(path) for path in removed}
            controller.update_progress(step=2, step_name="比对内容指纹")
            for i, sf in enumerate(scanned, 1):
                self._build_checkpoint(controller)
                virtual = sf.virtual
                digest = _hash_virtual_doc(self.project, sf) if virtual else hash_file(sf.path)
                prior = previous.files.get(sf.path)
                doc_id = _document_id(sf.path)
                cached = _read_summary(self.project, prior.summary_path) if prior else None
                if (not reindex and sf.path not in force_set and prior and prior.hash == digest
                        and doc_id in indexed_ids and cached is not None):
                    skipped.append(sf.path)
                    summaries.append(cached)
                    staged_idx.files[sf.path] = prior
                    continue

                controller.update_progress(step=3, step_name="解析和分析文档", processed_files=i)
                try:
                    content = (_load_virtual_doc_text(self.project, {"filename": sf.rel_path, "doc_id": sf.doc_id})
                               if virtual else parse_file(Path(sf.path)))
                    if not content.strip():
                        raise ValueError("没有可提取的文本")
                    if not virtual and hash_file(sf.path) != digest:
                        raise ValueError("构建期间文件已变更，请重试")
                except (OSError, ValueError) as exc:
                    raise ValueError(f"无法索引 {sf.rel_path}：{exc}") from exc
                if "[此页未提取到文本，可能需要 OCR]" in content:
                    log.append(f"部分页面缺少文本层，建议先进行 OCR：{sf.rel_path}")

                if cached is None or prior.hash != digest or rebuild_all or sf.path in force_set:
                    cached = _summarize_doc(sf, content, llm_cfg)
                    controller.update_progress(llm_calls=controller.llm_calls + 1)
                summary_id = hashlib.sha256(f"{doc_id}:{digest}".encode()).hexdigest()
                summary_path = f"{PER_DOC_DIR}/{summary_id}.md"
                staged_summaries[summary_id] = cached
                summaries.append(cached)
                staged_idx.files[sf.path] = IndexEntry(
                    path=sf.path, size=sf.size, mtime=sf.mtime, hash=digest,
                    ingested_at=utc_iso_z(), summary_path=summary_path,
                )
                location = sf.path if virtual else f"{Path(sf.root).name}/{sf.rel_path}"
                metadata = {"document_id": doc_id, "document_version": digest,
                            "embedding_model": settings.embedding_model, "parser_revision": 2,
                            "source_location": location, "knowledge_source": _source_key(sf.path)}
                replacements.append((content, Path(sf.rel_path).name, metadata))
                obsolete_ids.add(doc_id)
                (updated if prior else added).append(sf.path)

            store.remove_documents(obsolete_ids, persist=False)
            new_chunks = []
            new_metadata = {}
            for content, display, metadata in replacements:
                for chunk in chunk_text(content, source=display, size=settings.chunk_size,
                                        overlap=settings.chunk_overlap):
                    new_chunks.append(chunk)
                    new_metadata[id(chunk)] = {**metadata, "start": chunk.start, "end": chunk.end}
            store.add_chunks(new_chunks, metadata_fn=lambda chunk: new_metadata[id(chunk)], persist=False)
            self._build_checkpoint(controller)

            controller.update_progress(step=5, step_name="合成记忆摘要")
            memory_md, prompt = memory_version_service.read_current(self.project)
            if replacements or removed or not memory_md or not incremental:
                notes = memory_version_service.read_user_notes(self.project)
                if notes:
                    summaries.append("用户补充并确认的独立说明\n" + notes)
                memory_md = _synthesize_memory(self.project, summaries, llm_cfg)
                prompt = _build_prompt(self.project, memory_md)
            self._build_checkpoint(controller)

            controller.update_progress(step=7, step_name="校验知识点")
            features = get_runtime_features()
            active_chunks = {}
            for chunk in store.all_chunks():
                key = (chunk.metadata["knowledge_source"], chunk.metadata["document_version"])
                active_chunks.setdefault(key, []).append(chunk)
            existing_kps = kp_store.load_all(self.project)
            known_versions = {(kp.source.file, kp.doc_version) for kp in existing_kps if not kp.orphan}
            desired_sources = {source for source, _ in active_chunks}
            changed_sources = {_source_key(path) for path in removed}
            changed_sources.update(metadata["knowledge_source"] for _, _, metadata in replacements)
            if features.enable_knowledge_extraction:
                targets = [
                    (source, version, source_chunks)
                    for (source, version), source_chunks in active_chunks.items()
                    if source in changed_sources or (source, version) not in known_versions
                ]
                merged_kps, kp_result = KnowledgeExtractor(self.project).prepare_incremental(
                    targets, llm_cfg, desired_sources, strict=True,
                )
            else:
                merged_kps, _ = kp_store.merge_kps(
                    existing_kps, [], set(), desired_sources, affected_sources=changed_sources,
                )
                kp_result = None
            self._build_checkpoint(controller)

            controller.update_progress(step=8, step_name="发布构建结果")
            summary = (f"新增 {len(added)} · 更新 {len(updated)} · "
                       f"跳过 {len(skipped)} · 删除 {len(removed)}")
            with session_scope() as session:
                memory_version_service.write_current(
                    session, self.project, memory_md, prompt, expected_revision=revision,
                )
                if reindex or replacements or removed:
                    store.persist(session)
                    replace_index(session, self.project, staged_idx)
                for summary_id, contents in staged_summaries.items():
                    row = session.get(PerDocSummary, (self.project, summary_id))
                    if row is None:
                        session.add(PerDocSummary(project=self.project, doc_hash=summary_id,
                                                  content=contents, updated_at=utc_iso_z()))
                    else:
                        row.content = contents
                        row.updated_at = utc_iso_z()
                if merged_kps != existing_kps:
                    kp_store.replace_all(session, self.project, merged_kps)
                version = memory_version_service.record_version(
                    session, self.project, "ai_build", summary, memory_md, prompt,
                )
            mirrored = memory_version_service.mirror_current(self.project, memory_md, prompt)

            promoted_inferred = None
            try:
                from backend.services.legacy_service import promote_ready_to_build
                promoted_inferred = promote_ready_to_build(self.project)
            except Exception as exc:
                log.append(f"历史候选知识点未发布：{exc}")
            if not mirrored:
                log.append("摘要已发布到数据库，本地副本更新失败")
            controller.complete()
            result.update(status="completed", version_id=version["id"], vector_stats=store.stats(),
                          knowledge_points=kp_result, promoted_inferred=promoted_inferred,
                          memory_md_path=str(_memory_md_path(self.project)),
                          memory_prompt_path=str(_memory_prompt_path(self.project)))
            return result
        except _BuildCancelled:
            controller.complete(cancelled=True)
            return {**result, "status": "cancelled", "added": [], "updated": [], "removed": []}
        except Exception as exc:
            controller.complete(error=str(exc))
            raise

    @staticmethod
    def _build_checkpoint(controller) -> None:
        while controller.check_should_pause():
            time.sleep(0.2)
        if controller.check_should_cancel():
            raise _BuildCancelled

    # ------------------------------------------------------------------
    # memory read/write
    # ------------------------------------------------------------------

    def read_memory(self) -> dict:
        md = _memory_md_path(self.project)
        pt = _memory_prompt_path(self.project)
        memory_md, prompt = memory_version_service.read_current(self.project)
        return {
            "memory_md": memory_md,
            "memory_prompt": prompt,
            "memory_md_path": str(md),
            "memory_prompt_path": str(pt),
        }

    def save_memory(self, memory_md: str, regenerate_prompt: bool = True) -> dict:
        with memory_version_service.memory_write_lock(self.project):
            revision = memory_version_service.current_revision(self.project)
            prompt = (_build_prompt(self.project, memory_md) if regenerate_prompt
                      else memory_version_service.read_current(self.project)[1])
            self._publish_summary(memory_md, prompt, "user_edit", "用户手动编辑记忆摘要", revision)
        return self.read_memory()

    def save_prompt(self, prompt_text: str) -> dict:
        with memory_version_service.memory_write_lock(self.project):
            revision = memory_version_service.current_revision(self.project)
            memory_md, _ = memory_version_service.read_current(self.project)
            self._publish_summary(memory_md, prompt_text, "user_edit", "用户手动编辑记忆提示词", revision)
        return self.read_memory()

    def _publish_summary(self, memory_md: str, prompt: str, source: str, summary: str,
                         revision: str | None, *, notes: str | None = None) -> None:
        with session_scope() as session:
            memory_version_service.write_current(
                session, self.project, memory_md, prompt, expected_revision=revision,
            )
            memory_version_service.record_version(session, self.project, source, summary, memory_md, prompt)
            if notes is not None:
                memory_version_service.save_user_notes(session, self.project, notes)
        memory_version_service.mirror_current(self.project, memory_md, prompt)

    # ------------------------------------------------------------------
    # augment: merge user-supplied info into memory.md
    # ------------------------------------------------------------------

    def augment(self, info: str, llm_cfg: LLMConfig, note: str = "") -> dict:
        with memory_version_service.memory_write_lock(self.project):
            return self._augment(info, llm_cfg, note)

    def _augment(self, info: str, llm_cfg: LLMConfig, note: str) -> dict:
        info = (info or "").strip()
        if not info:
            raise ValueError("补充信息不能为空")
        md_path = _memory_md_path(self.project)
        revision = memory_version_service.current_revision(self.project)
        current, _ = memory_version_service.read_current(self.project)
        notes = memory_version_service.read_user_notes(self.project)

        sys_prompt = load_prompt("augment.txt") or DEFAULT_AUGMENT_SYS
        user = (
            f"项目: {self.project}\n\n"
            f"===== 现有 memory.md（INDEX） =====\n{current or '(空)'}\n"
            f"===== END =====\n\n"
            f"===== 用户补充信息 =====\n{info}\n"
            f"===== END =====\n\n"
            f"请输出**完整更新后**的 memory.md（保持 INDEX 风格：短、精、结构化，"
            f"新信息融入相应章节，不丢失原有条目；若新信息与原条目冲突，以新信息为准并在行末加 `(已更新)`；"
            f"若新信息引入了新模块/术语/关键词，补入对应章节）。仅输出 markdown 正文。"
        )
        raw = chat(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user},
            ],
            cfg=llm_cfg,
            temperature=0.1,
        )
        updated = raw.strip()
        if not updated.startswith("#"):
            updated = f"# {self.project} — 系统索引\n\n" + updated
        prompt_txt = _build_prompt(self.project, updated)
        entry = f"### {utc_iso_z()} {note}\n\n{info}"
        self._publish_summary(
            updated + "\n", prompt_txt, "ai_augment", note or "用户补充信息融合", revision,
            notes="\n\n".join(filter(None, (notes, entry))),
        )

        return {
            "ok": True,
            "project": self.project,
            "memory_md": updated,
            "memory_md_path": str(md_path),
            "memory_prompt_path": str(_memory_prompt_path(self.project)),
            "info_chars": len(info),
        }


# ---------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------

def _document_id(path: str) -> str:
    normalized = path if folders_store.is_virtual_path(path) else os.path.normcase(str(Path(path).resolve()))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _source_key(path: str) -> str:
    return f"{Path(path).name[-145:]}@{_document_id(path)[:32]}"


def _read_summary(project: str, path: str) -> str | None:
    if not path:
        return None
    value = read_per_doc(project, Path(path).stem)
    if value is not None:
        return value
    legacy = project_manager.mem_dir(project) / path
    return legacy.read_text(encoding="utf-8") if legacy.is_file() else None


def _summarize_doc(sf: ScannedFile, text: str, llm_cfg: LLMConfig) -> str:
    sys_prompt = load_prompt("per_doc.txt") or DEFAULT_PER_DOC
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    parts = []
    for start in range(0, len(text), 6000):
        user = f"文件: {sf.rel_path}\n字元位置: {start + 1}\n\n{text[start:start + 6000]}"
        raw = chat(
            messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}],
            cfg=llm_cfg, temperature=0.2,
        )
        parts.append(raw.strip())
    return f"# Source: `{sf.rel_path}`\n\n" + "\n\n".join(parts) + "\n"


def _synthesize_memory(project: str, summaries: list[str], llm_cfg: LLMConfig) -> str:
    if not summaries:
        return f"# {project} — 系统记忆\n\n(尚无文档可供合成)\n"
    sys_prompt = load_prompt("memory.txt") or DEFAULT_MEMORY_SYS

    def merge(text: str) -> str:
        return chat(
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": f"项目名称: {project}\n请合并这些资料摘要用于导航。\n\n{text}"},
            ],
            cfg=llm_cfg, temperature=0.1,
        ).strip()

    combined = "\n\n---\n\n".join(summaries)
    for _ in range(5):
        if len(combined) <= 30000:
            md = merge(combined)
            if not md.startswith("#"):
                md = f"# {project} — 系统记忆\n\n" + md
            return md + "\n"
        combined = "\n\n".join(merge(combined[i:i + 30000]) for i in range(0, len(combined), 30000))
    raise RuntimeError("项目摘要超过合成限制，原有构建仍可使用")


def _build_prompt(project: str, memory_md: str) -> str:
    """Deterministic prompt template wrapping memory.md."""
    tpl = load_prompt("memory_prompt.txt") or DEFAULT_PROMPT_TPL
    return tpl.replace("{{PROJECT}}", project).replace("{{MEMORY}}", memory_md.strip())


# ---------------------------------------------------------------------
# default prompts (used only when /prompts/*.txt is missing)
# ---------------------------------------------------------------------

DEFAULT_PER_DOC = (
    "你是资深文档分析专家。任务：为给定文档输出一份**结构化 Markdown 摘要**，"
    "供下游『压缩索引合成』与『RAG 检索』两个环节共同消费。\n\n"
    "核心原则（强约束）：\n"
    "1. **严格基于原文**：只抽取文档中明确出现的信息；不得基于常识、行业知识或相似系统补全；\n"
    "2. **信息忠诚**：字段名、数值、枚举、措辞保持原文一致，不改写、不归纳、不翻译；\n"
    "3. **原子条目**：每个 bullet 只承载一条事实，便于下游切片与检索；\n"
    "4. **不确定显性化**：凡是推断、跨段落拼接、含糊表述，一律放入『不确定点』，不得混入其它章节；\n"
    "5. **无内容的章节**：写 `（原文未涉及）`，**不要省略标题**，便于下游解析。\n\n"
    "必须输出的章节与要求：\n"
    "## 一句话摘要\n"
    "（≤60 字，点明文档主题与目的，不含推测）\n\n"
    "## 主要主题\n"
    "（3-6 条 bullet，覆盖文档核心议题）\n\n"
    "## 关键实体与术语\n"
    "（每条 1 行：`- 术语 — 原文定义或首次出现上下文`；含别名时写 `(别名: xxx)`）\n\n"
    "## 结构与模块（若存在）\n"
    "（列出文档描述的系统模块/子系统/组件；每条 1 行：`- 模块名 — 职责`）\n\n"
    "## 约束/规则\n"
    "（业务规则、输入约束、边界、异常路径各一条；原子化，保留原文数值与单位）\n\n"
    "## 数据与接口（若存在）\n"
    "（字段定义、枚举、接口签名；保持原文字面；格式：`- 字段/接口 — 类型/签名 — 说明`）\n\n"
    "## 不确定点\n"
    "（推测内容、冲突表述、原文含糊处；每条说明『不确定原因』）\n\n"
    "输出约束：\n"
    "- 只输出 Markdown 正文，不要代码围栏包裹整篇、不要前言结语；\n"
    "- 所有 7 个章节标题必须齐全；无内容章节写 `（原文未涉及）`；\n"
    "- 推测内容一律进入『不确定点』并以 `(推测)` 标注。"
)

DEFAULT_MEMORY_SYS = (
    "你是资深项目索引架构师。任务：基于所有逐文档摘要，合成一份**压缩索引** memory.md。\n\n"
    "定位（强约束）：\n"
    "这份 memory.md 的唯一作用是帮助 AI 在对话中**快速定位相关源文档与模块**——"
    "它**不是事实依据**。具体字段、数值、措辞、步骤、规则细节**都必须留给 RAG 检索原文**，"
    "因此 memory.md 要求**短、精、结构化、信息密度高，宁简勿详**。\n\n"
    "核心原则：\n"
    "1. **严格基于摘要**：不得编造摘要中未出现的模块、术语、流程；\n"
    "2. **每条可溯源**：每一条目末尾必须带 `源文档：xxx.md[, yyy.md]`；\n"
    "3. **同义合并**：识别并合并同义模块/术语（如『登录』=『用户认证』），取规范名，其余以 `(别名: xxx)` 标注；\n"
    "4. **推测显性化**：跨摘要推断的内容以 `(推测)` 标注，并尽量放入『未决 / 不确定』；\n"
    "5. **冲突显性化**：摘要间冲突时不擅自取舍，两方并列列出并标 `(冲突)`，归入『未决 / 不确定』。\n\n"
    "必须输出的章节与要求：\n"
    "# 项目概览\n"
    "（3-6 行：项目目标、核心业务、主要角色、关键外部依赖）\n\n"
    "# 模块目录\n"
    "（每个模块 1 行：`- 模块名 — 一句话职责 — 源文档：file1.md, file2.docx`）\n\n"
    "# 关键术语\n"
    "（每条 1 行：`- 术语 — 简释（≤30 字） — 源文档：xxx`）\n\n"
    "# 业务流程 / 数据流\n"
    "（每条 1 行提示性描述：`- 流程名：A → B → C — 源文档：xxx`，不展开步骤细节）\n\n"
    "# 约束速查\n"
    "（只列**约束类型与所在模块**，不展开具体数值：`- 登录密码复杂度约束 — 源文档：xxx`）\n\n"
    "# 关键词索引\n"
    "（**至少 30 条**，覆盖功能点/角色/流程/字段/状态/接口/异常；"
    "格式：`- 关键词：源文档1, 源文档2`；按字母或拼音排序）\n\n"
    "# 未决 / 不确定\n"
    "（推测、冲突、摘要中明确的未决项；每条注明原因）\n\n"
    "输出约束：\n"
    "- 只输出 Markdown 正文，不要代码围栏包裹整篇、不要前言结语、不要解释；\n"
    "- 所有 7 个章节标题必须齐全；无内容章节保留标题并写 `（暂无）`；\n"
    "- 每一条目必须带 `源文档：...`；推测标 `(推测)`，冲突标 `(冲突)`，别名标 `(别名: xxx)`。"
)

DEFAULT_AUGMENT_SYS = (
    "你是资深项目索引维护者。任务：把用户新提供的补充信息**融合**进现有 memory.md（一个压缩索引）。\n\n"
    "核心原则（强约束）：\n"
    "1. **保持 INDEX 风格**：短、精、条目化，不要展开成长篇正文，不要引入段落描述；\n"
    "2. **归位优先**：新信息必须优先分配到**合适的现有章节**"
    "（项目概览 / 模块目录 / 关键术语 / 业务流程 / 约束速查 / 关键词索引 / 未决）；\n"
    "3. **必要时新增**：若确无合适章节，可新增章节，但保持与现有风格（标题层级、条目格式）一致；\n"
    "4. **零丢失**：不得丢失任何既有条目；排序可调整但内容必须保留；\n"
    "5. **冲突处理**：新信息与既有条目冲突时，以新信息为准并在该行**行末追加 `(已更新)`**，"
    "原值可在『未决 / 不确定』中登记一条『历史：……（已被覆盖）』；\n"
    "6. **补充来源标注**：新增/修改的条目若来源于用户补充（而非原始文档），在行末**追加 `(补充)`**；\n"
    "7. **溯源完整**：所有条目必须带 `源文档：...`；用户未提供来源时写 `源文档：用户补充`；\n"
    "8. **同义合并**：若用户补充的概念与既有条目是同义（如补充『鉴权』而既有是『登录』），"
    "合并至既有条目，以 `(别名: 鉴权)` 追加，并在行末加 `(已更新)`，不得新建重复条目；\n"
    "9. **推测与冲突显性化**：用户补充中若含推测，保留 `(推测)` 标；若与既有条目冲突，按规则 5 处理。\n\n"
    "输出约束：\n"
    "- 输出**完整更新后的** memory.md 正文（Markdown），**不是 diff、不是增量片段**；\n"
    "- 不要解释、不要前言、不要代码围栏包裹整篇；\n"
    "- 保留原有 7 个章节标题；新增章节追加在末尾（『未决 / 不确定』之前）。"
)

DEFAULT_PROMPT_TPL = (
    "你是熟悉「{{PROJECT}}」项目的 AI 助手。\n\n"
    "====================\n"
    "双层知识源说明（强约束）\n"
    "====================\n"
    "下面的 SYSTEM INDEX 是该项目的**压缩索引**（memory.md），"
    "用于帮你**定位**相关模块和源文档——**它不是事实依据**。\n"
    "事实依据来自每次对话时随附的**『检索片段 / PRIMARY SOURCES』**，"
    "那是真正的权威原文，带有 `[文件名 #序号]` 元数据。\n\n"
    "====================\n"
    "行为规则（按顺序执行）\n"
    "====================\n"
    "1. **先读 INDEX**：了解项目全貌、模块划分、关键词与源文档对应关系，建立上下文；\n"
    "2. **主要依据『检索片段』作答**：所有具体细节"
    "（字段名、数值、枚举、步骤、措辞、规则、接口签名）必须来自检索片段，"
    "**不得基于 INDEX 推测或补全**——INDEX 中的简释只是线索，不是答案；\n"
    "3. **冲突以检索片段为准**：若检索片段与 INDEX 描述不一致，**原文优先**，"
    "并在答末以 1 行提示 `注：INDEX 描述与原文存在出入，以原文为准`；\n"
    "4. **检索片段不足以回答时**：\n"
    "   a. 如实告知信息缺失，**不得脑补**；\n"
    "   b. 根据 INDEX 指出**可能相关的源文档名**作为补救线索；\n"
    "   c. 建议用户在记忆中补充细节，或在问题中以 `@文件名` 引用该文档重新提问；\n"
    "5. **每条结论必须标注来源** `[文件名 #序号]`（来自检索片段元数据）；"
    "无法标注来源的结论，必须改写为『未在文档中找到相关信息』或归入不确定项；\n"
    "6. **推测显性化**：如确需给出推测性建议，独立成段并以 `(推测)` 开头，"
    "且不得与带引用的结论混排。\n\n"
    "====================\n"
    "回答格式建议\n"
    "====================\n"
    "- 首行：一句话直接答案（带核心引用）；\n"
    "- 随后：分条列出关键证据，每条末尾带 `[文件名 #序号]`；\n"
    "- 末尾：若有推测、缺失或冲突，单列『不确定项』段落。\n\n"
    "===== SYSTEM INDEX (memory.md) =====\n"
    "{{MEMORY}}\n"
    "===== END INDEX =====\n"
)
