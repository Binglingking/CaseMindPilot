"""Recursive local folder scanner for supported docs."""
from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from backend.core.parser import SUPPORTED_EXTS


@dataclass
class ScannedFile:
    path: str       # absolute local path, or virtual path for DB-backed uploads
    rel_path: str   # path relative to its root
    root: str
    size: int
    mtime: float
    virtual: bool = False   # True for uploads:// docs stored in DB (no local file)
    doc_id: str = ""        # DB document id (sha256 of content) for virtual docs

    def key(self) -> str:
        return self.path


def scan_folder(root: str) -> list[ScannedFile]:
    out: list[ScannedFile] = []
    p = Path(root).resolve()
    if not p.exists() or not p.is_dir():
        return out
    def stop_on_error(error: OSError) -> None:
        raise error

    for current, directories, files in os.walk(p, onerror=stop_on_error):
        directory = Path(current)
        directories[:] = sorted(name for name in directories
                                if (directory / name).resolve() == directory / name)
        for name in sorted(files):
            f = directory / name
            if name.startswith("~$") or f.suffix.lower() not in SUPPORTED_EXTS:
                continue
            resolved = f.resolve()
            if not resolved.is_relative_to(p):
                continue
            st = f.stat()
            if stat.S_ISREG(st.st_mode):
                out.append(ScannedFile(path=str(resolved), rel_path=str(f.relative_to(p)),
                                       root=str(p), size=st.st_size, mtime=st.st_mtime))
    return out


def scan_many(roots: Iterable[str]) -> list[ScannedFile]:
    seen: dict[str, ScannedFile] = {}
    for r in roots:
        for f in scan_folder(r):
            seen[f.path] = f   # later root wins; paths are absolute so usually unique
    return list(seen.values())


def hash_file(path: str, chunk: int = 1 << 16) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        while True:
            b = fp.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()
