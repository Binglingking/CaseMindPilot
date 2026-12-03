from __future__ import annotations

from backend.agents.memory_agent import MemoryAgent
from backend.core.llm import LLMConfig
from backend.services import build_log_service, memory_version_service


def scan(project: str) -> dict:
    return MemoryAgent(project).scan()


def build(project: str, llm_cfg: LLMConfig,
          force_files: list[str] | None = None,
          rebuild_all: bool = False,
          incremental: bool = True) -> dict:
    with memory_version_service.memory_write_lock(project, blocking=False):
        build_id = build_log_service.create_build_log(project, "full" if rebuild_all else "incremental")
        try:
            result = MemoryAgent(project).build(
                llm_cfg, force_files, rebuild_all=rebuild_all, incremental=incremental,
            )
        except Exception as exc:
            build_log_service.complete_build(project, build_id, str(exc), status="error")
            raise

        if result["log"]:
            build_log_service.append_log_lines(project, build_id, result["log"])
        if result["status"] == "cancelled":
            build_log_service.complete_build(project, build_id, "用户取消", status="cancelled")
        else:
            summary = " · ".join(
                f"{label} {len(result[key])}"
                for label, key in (("新增", "added"), ("更新", "updated"), ("跳过", "skipped"), ("删除", "removed"))
            )
            build_log_service.set_build_version(project, build_id, result["version_id"])
            build_log_service.complete_build(project, build_id, summary)
        return result


def read(project: str) -> dict:
    return MemoryAgent(project).read_memory()


def save(project: str, memory_md: str, regenerate_prompt: bool = True) -> dict:
    return MemoryAgent(project).save_memory(memory_md, regenerate_prompt)


def save_prompt(project: str, prompt_text: str) -> dict:
    return MemoryAgent(project).save_prompt(prompt_text)


def augment(project: str, info: str, llm_cfg: LLMConfig, note: str = "") -> dict:
    return MemoryAgent(project).augment(info, llm_cfg, note)
