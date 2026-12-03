"""轻量 Git 客户端 — 获取代码变更信息，辅助根因分析。

不依赖任何外部 Git 库，通过 subprocess 调用 git CLI。
如果 git 不可用，所有方法返回空结果，不阻塞主流程。
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any


@dataclass
class GitChange:
    """单个 Git 变更记录。"""
    commit_hash: str = ""
    author: str = ""
    date: str = ""
    message: str = ""
    files: list[str] = field(default_factory=list)
    diff_summary: str = ""


class GitClient:
    """轻量 Git 客户端。

    使用方式：
        client = GitClient("/path/to/repo")
        changes = await client.get_recent_changes(since="2026-07-14")
        blame = await client.blame("src/main.py", 42)
    """

    def __init__(self, repo_path: str = ""):
        self.repo_path = repo_path
        self._available: bool | None = None

    async def _run(self, *args: str, cwd: str | None = None, _bypass_check: bool = False) -> str:
        """运行 git 命令，返回 stdout。

        Args:
            *args: git 命令参数
            cwd: 工作目录
            _bypass_check: 内部使用，跳过可用性检查（避免递归）
        """
        if not _bypass_check and not await self.is_available():
            return ""

        try:
            proc = await asyncio.create_subprocess_exec(
                "git", *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd or self.repo_path or None,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                return ""
            return stdout.decode("utf-8", errors="replace").strip()
        except Exception:
            return ""

    async def is_available(self) -> bool:
        """检查 git 是否可用。"""
        if self._available is not None:
            return self._available

        cwd = self.repo_path or os.getcwd()
        result = await self._run("rev-parse", "--git-dir", cwd=cwd, _bypass_check=True)
        self._available = bool(result)
        return self._available

    async def get_recent_changes(
        self, since: str = "", max_count: int = 5
    ) -> list[dict[str, Any]]:
        """获取最近的变更记录。

        Args:
            since: 起始时间，格式 YYYY-MM-DD 或 ISO 时间戳
            max_count: 最多返回条数

        Returns:
            变更记录列表
        """
        args = ["log", f"--max-count={max_count}", "--format=%H|%an|%ai|%s", "--name-only"]
        if since:
            # 提取日期部分
            date_part = since[:10] if since else ""
            if date_part:
                args.append(f"--since={date_part}")

        output = await self._run(*args)
        if not output:
            return []

        changes = []
        current: dict[str, Any] | None = None

        for line in output.split("\n"):
            line = line.strip()
            if not line:
                continue
            if "|" in line and len(line.split("|")) >= 4:
                # 新的 commit
                parts = line.split("|", 3)
                current = {
                    "commit_hash": parts[0][:8],
                    "author": parts[1],
                    "date": parts[2],
                    "message": parts[3],
                    "files": [],
                }
                changes.append(current)
            elif current is not None:
                # 文件列表
                current["files"].append(line)

        return changes[:max_count]

    async def blame(self, file_path: str, line: int) -> dict[str, Any] | None:
        """获取文件某行的最后修改者。

        Args:
            file_path: 文件路径（相对于 repo root）
            line: 行号

        Returns:
            包含 author, commit_hash, date, summary 的字典
        """
        output = await self._run("blame", "-L", f"{line},{line}", "--porcelain", file_path)
        if not output:
            return None

        result: dict[str, Any] = {}
        for line_text in output.split("\n"):
            if line_text.startswith("author "):
                result["author"] = line_text[7:]
            elif line_text.startswith("author-mail "):
                result["author_email"] = line_text[12:].strip("<>")
            elif line_text.startswith("author-time "):
                result["author_time"] = line_text[12:]
            elif line_text.startswith("summary "):
                result["summary"] = line_text[8:]
            elif len(line_text) == 40 and all(c in "0123456789abcdef" for c in line_text):
                result["commit_hash"] = line_text[:8]

        return result if result else None

    async def get_diff(self, commit_hash: str = "HEAD") -> str:
        """获取指定 commit 的 diff。

        Args:
            commit_hash: commit hash，默认 HEAD

        Returns:
            diff 文本（截断到 5000 字符）
        """
        output = await self._run("diff", f"{commit_hash}~1", commit_hash, "--stat")
        return output[:5000] if output else ""

    async def get_changed_files(self, since: str = "") -> list[str]:
        """获取变更的文件列表。

        Args:
            since: 起始时间（YYYY-MM-DD 格式）

        Returns:
            文件路径列表
        """
        args = ["diff", "--name-only", "HEAD"]
        if since:
            date_part = since[:10] if since else ""
            if date_part:
                # git diff 不支持 --since，改用 git log 找出变更文件
                log_args = ["log", f"--since={date_part}", "--name-only", "--format=", "HEAD"]
                output = await self._run(*log_args)
                if not output:
                    return []
                return [f for f in output.split("\n") if f.strip()]

        output = await self._run(*args)
        if not output:
            return []
        return [f for f in output.split("\n") if f.strip()]