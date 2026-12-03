#!/usr/bin/env python3
"""Stop only the CaseMindPilot launcher recorded by ``run.py``.

This deliberately never kills a process merely because it occupies a port:
ports may belong to unrelated local applications.
"""
from __future__ import annotations

import json
import os
import subprocess
import ctypes
from ctypes import wintypes
from pathlib import Path


ROOT = Path(__file__).resolve().parent
RUNTIME_FILE = ROOT / ".casemindpilot.runtime.json"


def _is_running(pid: int) -> bool:
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _process_token(pid: int) -> int | None:
    if os.name != "nt":
        return None
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        created = wintypes.FILETIME()
        exited = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        ok = ctypes.windll.kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created), ctypes.byref(exited),
            ctypes.byref(kernel), ctypes.byref(user),
        )
        if not ok:
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def main() -> int:
    if not RUNTIME_FILE.exists():
        print("[info] No CaseMindPilot launcher runtime record found; nothing stopped.")
        return 0
    try:
        data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
        launcher_pid = int(data["launcher_pid"])
        expected_token = data.get("process_token")
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"[warn] Invalid runtime record: {error}")
        RUNTIME_FILE.unlink(missing_ok=True)
        return 1

    if not _is_running(launcher_pid):
        print("[info] Recorded launcher is no longer running.")
        RUNTIME_FILE.unlink(missing_ok=True)
        return 0

    if expected_token is not None and _process_token(launcher_pid) != expected_token:
        print("[warn] Runtime record PID has been reused; refusing to stop it.")
        RUNTIME_FILE.unlink(missing_ok=True)
        return 1

    if os.name == "nt":
        result = subprocess.run(["taskkill", "/F", "/T", "/PID", str(launcher_pid)])
        if result.returncode != 0:
            return result.returncode
    else:
        os.kill(launcher_pid, 15)
    RUNTIME_FILE.unlink(missing_ok=True)
    print(f"[ok] Stopped CaseMindPilot launcher process tree ({launcher_pid}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
