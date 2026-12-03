"""Project isolation and lifecycle management.

项目元数据主存储为 SQLite ``projects`` 表；``project.json`` 只作为 DB 未就绪时
的 fallback 读取路径（不再写入）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime
from pathlib import Path

from sqlalchemy import delete, select

from backend.config import settings
from backend.core.timeutil import utc_iso_z

logger = logging.getLogger(__name__)

PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9_\-一-龥]{1,64}$")

# 惰性导入 DB 模块，避免循环依赖
_DB_AVAILABLE = False


def sanitize_name(name: str) -> str:
    name = (name or "").strip()
    if not PROJECT_NAME_RE.match(name):
        raise ValueError("Invalid project name (allowed: letters, digits, _, -, Chinese; max 64 chars).")
    return name


def _hash_password(password: str) -> str:
    """PBKDF2-SHA256 with random salt."""
    salt = secrets.token_hex(16)
    pw_hash = hashlib.pbkdf2_hmac(
        'sha256', password.encode('utf-8'), salt.encode('utf-8'), 100000,
    ).hex()
    return f"{salt}:{pw_hash}"


def _verify_password(stored: str, password: str) -> bool:
    """Verify password against stored hash."""
    try:
        salt, pw_hash = stored.split(":", 1)
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac(
        'sha256', password.encode('utf-8'), salt.encode('utf-8'), 100000,
    ).hex()
    return computed == pw_hash


# ── DB helpers (lazy import to avoid circular deps) ──────────────────────


def _get_project_model():
    from backend.db.models import Project as ProjectModel
    return ProjectModel


def _get_session_scope():
    from backend.db.session import session_scope as _scope
    return _scope


def _try_db_read(project: str) -> dict | None:
    """尝试从 DB 读取项目记录，DB 不可用时返回 None。"""
    try:
        ProjectModel = _get_project_model()
        with _get_session_scope()() as session:
            row = session.get(ProjectModel, project)
            if row is not None:
                return {
                    "name": row.project,
                    "created_at": row.created_at or "",
                    "owner": row.owner or "",
                    "has_password": bool(row.password_hash),
                    "password_hash": row.password_hash or "",
                }
    except Exception:
        pass
    return None


def _read_project_json(name: str) -> dict | None:
    """从旧 project.json 读取（fallback）。"""
    meta_path = settings.memory_dir / name / "project.json"
    if not meta_path.exists():
        return None
    try:
        return json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None


class ProjectManager:
    """Directory-layout based project management."""

    def __init__(self):
        self.root_docs = settings.docs_dir
        self.root_mem = settings.memory_dir
        self.root_vec = settings.vector_dir
        self.root_out = settings.outputs_dir

    def list_projects(self) -> list[dict]:
        # 优先 DB，目录扫描作为兜底
        names: set[str] = set()
        try:
            ProjectModel = _get_project_model()
            with _get_session_scope()() as session:
                rows = session.scalars(select(ProjectModel.project)).all()
                names.update(rows)
        except Exception:
            logger.warning("读取项目数据库失败，尝试读取旧项目目录", exc_info=True)
        # 目录扫描兜底（DB 未初始化或自动发现的项目）
        for d in self.root_docs.glob("*"):
            if d.is_dir() and d.name != "_global" and PROJECT_NAME_RE.fullmatch(d.name):
                names.add(d.name)
        for d in self.root_mem.glob("*"):
            if d.is_dir() and d.name != "_global" and PROJECT_NAME_RE.fullmatch(d.name):
                names.add(d.name)
        return [self.get_meta(n) for n in sorted(names)]

    def create(self, name: str) -> dict:
        name = sanitize_name(name)
        reserved = {"_global", "con", "prn", "aux", "nul"}
        reserved.update(f"{prefix}{n}" for prefix in ("com", "lpt") for n in range(1, 10))
        if name.casefold() in reserved:
            raise ValueError("该名称为系统保留名称，请使用其他项目名")
        from backend.services.memory_version_service import memory_write_lock

        with memory_write_lock(name.casefold()):
            return self._create(name)

    def _create(self, name: str) -> dict:
        paths = (
            self.root_docs / name, self.root_mem / name,
            self.root_out / "xmind" / name, self.root_out / "testcases" / name,
            self.root_out / "req_analysis" / name,
        )
        created = []
        ProjectModel = _get_project_model()
        try:
            with _get_session_scope()() as session:
                existing = set(session.scalars(select(ProjectModel.project)))
                for path in paths:
                    existing.update(p.name for p in path.parent.glob("*") if p.is_dir())
                if any(other != name and other.casefold() == name.casefold() for other in existing):
                    raise ValueError("已有同名项目，项目名不能只在大小写上不同")
                for path in paths:
                    if not path.exists():
                        path.mkdir(parents=True)
                        created.append(path)
                    elif not path.is_dir():
                        raise OSError(f"项目目录与文件重名：{path.name}")
                if session.get(ProjectModel, name) is None:
                    session.add(ProjectModel(project=name, created_at=utc_iso_z()))
        except Exception:
            for path in reversed(created):
                try:
                    path.rmdir()
                except OSError:
                    logger.warning("项目创建失败后无法移除目录 %s", path, exc_info=True)
            raise
        return self.get_meta(name)

    def get_meta(self, name: str) -> dict:
        """获取项目元数据（不含密码哈希）。优先 DB，fallback 到 project.json。"""
        name = sanitize_name(name)
        # 尝试 DB
        db_row = _try_db_read(name)
        if db_row is not None:
            return {
                "name": db_row["name"],
                "created_at": db_row["created_at"],
                "has_password": db_row["has_password"],
                "owner": db_row["owner"],
            }
        # fallback: project.json
        raw = _read_project_json(name)
        if raw is None:
            return {"name": name, "created_at": "", "has_password": False, "owner": ""}
        return {
            "name": raw.get("name", name),
            "created_at": raw.get("created_at", ""),
            "has_password": bool(raw.get("password_hash", "")),
            "owner": raw.get("owner", ""),
        }

    def set_password(self, name: str, owner: str, password: str) -> dict:
        """设置项目所有者与密码。主存储为 DB。"""
        name = sanitize_name(name)
        if not owner.strip():
            raise ValueError("所有者姓名不能为空")
        if len(password) < 4:
            raise ValueError("密码至少需要4个字符")
        password_hash = _hash_password(password)
        created_at = utc_iso_z()
        try:
            ProjectModel = _get_project_model()
            with _get_session_scope()() as session:
                row = session.get(ProjectModel, name)
                if row is not None:
                    row.owner = owner.strip()
                    row.password_hash = password_hash
                else:
                    session.add(ProjectModel(
                        project=name, created_at=created_at,
                        owner=owner.strip(), password_hash=password_hash,
                    ))
        except Exception:
            logger.warning("DB 不可用，密码设置仅写入 project.json")
        return self.get_meta(name)

    def verify_password(self, name: str, password: str) -> bool:
        """验证项目密码。DB 优先，fallback 到 project.json。无密码时返回 True。"""
        name = sanitize_name(name)
        # 尝试 DB
        db_row = _try_db_read(name)
        if db_row is not None:
            stored = db_row.get("password_hash", "")
            if not stored:
                return True
            return _verify_password(stored, password)
        # fallback: project.json
        raw = _read_project_json(name)
        if raw is None:
            return True
        stored = raw.get("password_hash", "")
        if not stored:
            return True
        return _verify_password(stored, password)

    def change_password(self, name: str, old_password: str, new_password: str) -> dict:
        """修改项目密码。DB 优先，fallback 到 project.json。"""
        name = sanitize_name(name)
        if len(new_password) < 4:
            raise ValueError("新密码至少需要4个字符")
        if not self.verify_password(name, old_password):
            raise ValueError("原密码错误")
        new_hash = _hash_password(new_password)
        # 尝试 DB
        try:
            ProjectModel = _get_project_model()
            with _get_session_scope()() as session:
                row = session.get(ProjectModel, name)
                if row is not None:
                    row.password_hash = new_hash
                    return self.get_meta(name)
        except Exception:
            pass
        # fallback: project.json
        raw = _read_project_json(name)
        if raw is None:
            raise ValueError("项目不存在")
        raw["password_hash"] = new_hash
        meta_path = self.root_mem / name / "project.json"
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.get_meta(name)

    def docs_dir(self, name: str) -> Path:
        name = sanitize_name(name)
        d = self.root_docs / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def mem_dir(self, name: str) -> Path:
        name = sanitize_name(name)
        d = self.root_mem / name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def out_testcase_dir(self, name: str) -> Path:
        d = self.root_out / "testcases" / sanitize_name(name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def out_xmind_dir(self, name: str) -> Path:
        d = self.root_out / "xmind" / sanitize_name(name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def out_req_analysis_dir(self, name: str) -> Path:
        d = self.root_out / "req_analysis" / sanitize_name(name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def batch_root(self, name: str, kind: str) -> Path:
        """Root dir for batch generation folders. kind ∈ {testcase, xmind}."""
        sub = "testcases" if kind == "testcase" else "xmind"
        d = self.root_out / sub / sanitize_name(name)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def batch_dir(self, name: str, kind: str, batch_name: str) -> Path:
        """A specific batch's folder."""
        d = self.batch_root(name, kind) / batch_name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list_docs(self, name: str) -> list[dict]:
        out = []
        for p in sorted(self.docs_dir(name).glob("*")):
            if p.is_file():
                out.append({
                    "name": p.name,
                    "size": p.stat().st_size,
                    "mtime": datetime.utcfromtimestamp(p.stat().st_mtime).isoformat() + "Z",
                })
        return out

    def delete(self, name: str) -> dict:
        name = sanitize_name(name)
        from backend.services.memory_version_service import memory_write_lock

        with memory_write_lock(name, blocking=False):
            return self._delete(name)

    def _delete(self, name: str) -> dict:
        import shutil

        ProjectModel = _get_project_model()
        with _get_session_scope()() as session:
            session.execute(delete(ProjectModel).where(ProjectModel.project == name))
        # M1-1 第 3 点（用户已确认：级联删除）：先清 ATP 侧数据（环境配置 + 执行数据），
        # 最佳努力——清理失败只记录在返回值里，绝不让 CaseMind 项目删除本身失败。
        atp_purge = purge_atp_project_data(name)
        # 再清文件系统
        dirs_to_remove = [
            self.root_docs / name,
            self.root_mem / name,
            self.root_out / "testcases" / name,
            self.root_out / "xmind" / name,
            self.root_out / "req_analysis" / name,
        ]
        for d in dirs_to_remove:
            if d.exists():
                shutil.rmtree(d)
        for pat in (f"{name}.chunks.*", f"{name}.kps.*", f"{name}.knowledge_points.*",
                    f"{name}.bm25.*", f"{name}.faiss", f"{name}.npy", f"{name}.meta.jsonl"):
            for f in self.root_vec.glob(pat):
                f.unlink(missing_ok=True)
        return {"ok": True, "name": name, "atp_purge": atp_purge}


def count_atp_project_data(project_name: str) -> dict:
    """统计该项目在 ATP 侧的将删数据量（删除前二次确认弹窗用它高亮提示）。只读。"""
    from backend.aitestpilot.project_purge import count_project_data

    try:
        return count_project_data(project_name)
    except Exception:  # noqa: BLE001 - 统计失败不该阻塞删除确认
        return {}


def purge_atp_project_data(project_name: str) -> dict:
    """M1-1 第 3 点：级联清理该项目的 ATP 环境配置与执行数据（用户已确认策略）。

    最佳努力：任何失败只如实回报，绝不让 CaseMind 的项目删除流程失败（红线）。
    """
    from backend.aitestpilot.project_purge import purge_project_data

    try:
        return purge_project_data(project_name)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "counts": {}, "errors": [str(e)]}


project_manager = ProjectManager()
