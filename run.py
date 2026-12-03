#!/usr/bin/env python3
"""
CaseMindPilot -- One-click launcher.
  python run.py              Start backend (8900) + frontend (5174), open browser
  python run.py --no-browser No auto-open
  python run.py --no-reload  Backend without --reload
  python run.py --lan        Bind backend to 0.0.0.0 so other machines on the LAN can connect

Ctrl+C once stops both cleanly. Ports do not conflict with old CaseMind (8888/5173).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
IS_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts" if IS_WIN else "bin") / ("python.exe" if IS_WIN else "python")
DEPS_MARK = VENV / ".deps_ok"
FRONTEND_DIR = ROOT / "frontend"
BACKEND_PORT = 8900
FRONTEND_PORT = 5174
RUNTIME_FILE = ROOT / ".casemindpilot.runtime.json"

# --reload 的默认触发范围是"工作目录下所有 *.py"，会连 .venv/Lib/site-packages 一起监视。
# 曾在 .venv 内安装/升级依赖时触发后端整进程重启（依赖被替换的瞬间子进程起不来），
# 进而让 launcher 判定"backend exited"并停掉整套服务（正在使用的平台被中断）。
#
# 修复方式：不靠排除，直接把监视范围收窄到后端业务代码目录。原因是 uvicorn 的
# --reload-exclude 两条路都不通（均已实测）：
#   1) 相对目录（".venv"）不生效：FileFilter 内部用 `exclude_dir in path.parents` 比较，
#      而 watchfiles 回调传入的是绝对路径，相对 Path 永远匹配不上，排除被静默忽略；
#   2) 改传绝对路径会在目录不存在时崩溃：uvicorn 对非目录 pattern 会执行
#      Path.cwd().glob(绝对 pattern)，pathlib 直接抛 NotImplementedError 导致启动失败。
# 因此这里只监视 backend/，.venv 与其它运行期目录天然不在范围内。
RELOAD_WATCH_DIR = ROOT / "backend"

# UTF-8 hardening
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("PYTHONUTF8", "1")
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if IS_WIN:
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass

def color(code: str) -> str:
    return code if hasattr(sys.stdout, 'isatty') and sys.stdout.isatty() else ""

OK = color("\033[32m")
ERR = color("\033[31m")
INFO = color("\033[36m")
RESET = color("\033[0m")

def log(msg: str, col: str = INFO) -> None:
    print(f"{col}[CaseMindPilot]{RESET} {msg}", flush=True)

def which(name: str) -> str:
    p = shutil.which(name)
    if not p:
        log(f"Cannot find `{name}` in PATH.", ERR)
        sys.exit(1)
    return p

def ensure_backend() -> None:
    if not VENV_PY.exists():
        log("Creating virtual environment...")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV)])
    healthy = False
    if DEPS_MARK.exists():
        healthy = subprocess.call(
            [str(VENV_PY), "-c", "import fastapi, numpy, pandas, sqlalchemy"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) == 0
    if not healthy:
        log("Installing backend dependencies (one-time)...")
        subprocess.check_call([str(VENV_PY), "-m", "pip", "install", "-q", "--upgrade", "pip"])
        subprocess.check_call([str(VENV_PY), "-m", "pip", "install", "-q", "-r", str(ROOT / "backend" / "requirements.txt")])
        DEPS_MARK.touch()

def ensure_frontend() -> None:
    if not (FRONTEND_DIR / "node_modules").exists():
        npm = which("npm.cmd" if IS_WIN else "npm")
        log("Installing frontend dependencies (one-time)...")
        command = "ci" if (FRONTEND_DIR / "package-lock.json").exists() else "install"
        subprocess.check_call([npm, command], cwd=str(FRONTEND_DIR))

def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        try:
            s.connect(("127.0.0.1", port))
            return True
        except OSError:
            return False

def ensure_port_available(port: int) -> None:
    """拒绝占用端口，绝不关闭不属于本项目的进程。"""
    if port_open(port):
        raise RuntimeError(
            f"Port {port} is already in use. CaseMindPilot may already be running "
            "(open http://127.0.0.1:5174) - run stop.bat first, or stop the "
            "application that owns the port."
        )


def write_runtime_file() -> None:
    RUNTIME_FILE.write_text(
        json.dumps({
            "launcher_pid": os.getpid(),
            "process_token": process_token(os.getpid()),
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def clear_runtime_file() -> None:
    try:
        RUNTIME_FILE.unlink()
    except FileNotFoundError:
        pass


def process_token(pid: int) -> int | None:
    """返回 Windows 进程创建时间，用于防止 PID 复用时误杀。"""
    if not IS_WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes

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
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            )
            if not ok:
                return None
            return (created.dwHighDateTime << 32) | created.dwLowDateTime
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None

def detect_lan_ip() -> str | None:
    """尽力猜出一个可被局域网访问的本机 IPv4;失败返回 None。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            # 目标不需要真的可达,只是让内核挑一个出网接口
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return None


def wait_port(port: int, timeout: float = 60) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(port):
            return True
        time.sleep(0.3)
    log(f"Port {port} not ready within {int(timeout)}s.", ERR)
    return False

def start_backend(reload: bool, host: str) -> subprocess.Popen:
    cmd = [str(VENV_PY), "-m", "uvicorn", "backend.main:app",
             "--host", host, "--port", str(BACKEND_PORT), "--no-access-log",
             # Windows 下 --reload 会让 uvicorn 选用 SelectorEventLoop，而
             # Playwright 需要 ProactorEventLoop 才能拉起浏览器子进程。
             "--loop", "backend.uvicorn_loop:proactor_loop_factory"]
    if reload:
        cmd.append("--reload")
        cmd.extend(["--reload-dir", str(RELOAD_WATCH_DIR)])
    env = os.environ.copy()
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    log(f"Backend  -> http://{host}:{BACKEND_PORT}", INFO)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WIN else 0
    return subprocess.Popen(cmd, cwd=str(ROOT), env=env, creationflags=flags)

def start_frontend() -> subprocess.Popen:
    npm = which("npm.cmd" if IS_WIN else "npm")
    env = os.environ.copy()
    env.setdefault("FORCE_COLOR", "1")
    log(f"Frontend -> http://127.0.0.1:{FRONTEND_PORT}", INFO)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WIN else 0
    return subprocess.Popen([npm, "run", "dev"], cwd=str(FRONTEND_DIR), env=env, creationflags=flags)

def stop_proc(proc: subprocess.Popen, name: str) -> None:
    if proc.poll() is not None:
        return
    log(f"Stopping {name} (pid={proc.pid})...", INFO)
    try:
        if IS_WIN:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)

def main() -> int:
    parser = argparse.ArgumentParser(description="CaseMindPilot launcher")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-reload", action="store_true")
    parser.add_argument(
        "--lan",
        action="store_true",
        help="Bind backend to 0.0.0.0 so other machines on the LAN can connect "
             "(frontend already listens on 0.0.0.0).",
    )
    args = parser.parse_args()
    backend_host = "0.0.0.0" if args.lan else "127.0.0.1"

    log(f"Project root: {ROOT}", INFO)
    ensure_backend()
    ensure_frontend()

    procs = []
    owns_runtime_file = False
    try:
        ensure_port_available(BACKEND_PORT)
        ensure_port_available(FRONTEND_PORT)
        write_runtime_file()
        owns_runtime_file = True
        procs.append(("backend", start_backend(reload=not args.no_reload, host=backend_host)))
        procs.append(("frontend", start_frontend()))

        wait_port(BACKEND_PORT)
        wait_port(FRONTEND_PORT)

        log(f"Ready. Backend: http://127.0.0.1:{BACKEND_PORT}  Frontend: http://127.0.0.1:{FRONTEND_PORT}", OK)
        if args.lan:
            lan_ip = detect_lan_ip()
            if lan_ip:
                log(f"LAN access -> http://{lan_ip}:{FRONTEND_PORT}  (backend: http://{lan_ip}:{BACKEND_PORT})", OK)
                log("If others cannot connect, allow inbound TCP for these ports in Windows Firewall.", INFO)
            else:
                log("Could not auto-detect LAN IP. Run `ipconfig` and share the IPv4 of your active adapter.", INFO)
        log("Press Ctrl+C to stop all services.", INFO)

        if not args.no_browser:
            try:
                webbrowser.open(f"http://127.0.0.1:{FRONTEND_PORT}")
            except Exception:
                pass

        while procs:
            for name, p in list(procs):
                rc = p.poll()
                if rc is not None:
                    log(f"{name} exited (code={rc}), shutting down...", ERR)
                    procs.remove((name, p))
                    raise KeyboardInterrupt
            time.sleep(0.5)
        return 0
    except KeyboardInterrupt:
        log("Shutting down...", INFO)
        return 0
    finally:
        for name, p in procs:
            stop_proc(p, name)
        if owns_runtime_file:
            clear_runtime_file()
            log("All stopped.", OK)

if __name__ == "__main__":
    sys.exit(main())
