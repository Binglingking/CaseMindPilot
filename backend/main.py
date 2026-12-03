from __future__ import annotations

import logging
import os
import sys
import time
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router
from backend.api.routes_aitestpilot import router as atp_router
from backend.api.routes_tasks import router as tasks_router
from backend.config import settings
from backend.db.session import ensure_schema, init_engine


# ---- UTF-8 hardening --------------------------------------------------------
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("PYTHONUTF8", "1")
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
if sys.platform == "win32":
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass


# ---- 结构化 JSON 日志（K8s stdout 收集）--------------------------------------
try:
    from pythonjsonlogger import jsonlogger as _jl
    _json_handler = logging.StreamHandler(sys.stdout)
    _json_handler.setFormatter(
        _jl.JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logging.basicConfig(level=logging.INFO, handlers=[_json_handler], force=True)
except ImportError:
    pass  # 本地开发无 python-json-logger 时走默认格式

# HTTP 请求日志（保留原有格式，和 JSON 日志并行输出到 stdout）
_http_log = logging.getLogger("casemindpilot.http")
if not _http_log.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter("%(asctime)s [http] %(message)s", "%H:%M:%S"))
    _http_log.addHandler(_h)
    _http_log.setLevel(logging.INFO)
    _http_log.propagate = False


# ---- DB 初始化（同步：CaseMind 的 SQLAlchemy + Alembic）----------------------
init_engine()
ensure_schema()


# K8s 部署时通过 Dockerfile ENV 注入 APP_ROOT_PATH=/v2/tc-lapp-casemind；
# 本地开发不设，值为空串，routes 走原生 /api。
# FastAPI 的 root_path 只影响 OpenAPI/Swagger 的 servers 字段和
# request.scope["root_path"]，不改变 route 匹配。nginx 会剥掉前缀再转发，
# 所以下面 include_router 保持 prefix="/api"。
_ROOT_PATH = os.environ.get("APP_ROOT_PATH", "")

app = FastAPI(title=settings.app_name, version="0.1.0", root_path=_ROOT_PATH)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def readable_request_log(request: Request, call_next):
    started = time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception:
        elapsed = (time.perf_counter() - started) * 1000
        path = unquote(request.url.path)
        query = unquote(request.url.query)
        full = path + (f"?{query}" if query else "")
        _http_log.exception("%s %s -> 500 (%.1fms)", request.method, full, elapsed)
        raise
    elapsed = (time.perf_counter() - started) * 1000
    path = unquote(request.url.path)
    query = unquote(request.url.query)
    full = path + (f"?{query}" if query else "")
    level = logging.INFO if status < 400 else logging.WARNING
    _http_log.log(level, "%s %s -> %d (%.1fms)", request.method, full, status, elapsed)
    return response


@app.middleware("http")
async def project_access_guard(request: Request, call_next):
    """校验受保护项目的访问权限。

    项目身份来源（M1-6）：
      1. 请求头 ``X-CaseMind-Project``（CaseMind 与 PILOT 客户端均传）；
      2. ``/api/atp/*`` 上从查询串取 ``project_id`` / ``project``；
      3. ``/api/atp/*`` 写接口（POST/PUT/PATCH）在 JSON 且体积受限时读取请求体的项目。

    说明：仅在能明确认定项目名时才校验，无法确定项目的探测与列项目列表一律放行，避免误伤。
    请求体已由中间件缓存，下游仍可正常解析。阀值统计带 Redis 缓存（15 分钟），避免每次请求各走 bcrypt。
    """
    project = request.headers.get("X-CaseMind-Project", "")
    if project:
        project = unquote(project)
    if not project and request.url.path.startswith("/api/atp"):
        # ATP 端点：从查询串推断项目（ATP 客户端已在请求头传，此处为兼容）
        params = request.query_params
        project = (params.get("project_id") or params.get("project") or "").strip()
        # M1-6 补强：写接口（POST/PUT/PATCH）的项目常在请求体里，
        # 仅看查询串会漏判（例：POST /api/atp/runs 体内 project_id）。
        # 仅对 JSON 且体积受限的请求读体，避免消费大文件上传。
        if not project and request.method in ("POST", "PUT", "PATCH"):
            content_type = (request.headers.get("content-type") or "").lower()
            try:
                content_length = int(request.headers.get("content-length") or 0)
            except (TypeError, ValueError):
                content_length = 0
            if "application/json" in content_type and 0 < content_length <= 64 * 1024:
                try:
                    payload = await request.json()
                except Exception:  # noqa: BLE001 - 体不合法时交给下游报 422
                    payload = None
                if isinstance(payload, dict):
                    project = str(payload.get("project_id") or payload.get("project") or "").strip()
    if not project:
        return await call_next(request)

    project_key = request.headers.get("X-CaseMind-Key", "")
    if project_key:
        project_key = unquote(project_key)
    from backend.core.project import project_manager
    meta = project_manager.get_meta(project)

    if meta.get("has_password"):
        if not project_key:
            return JSONResponse(
                status_code=403,
                content={"detail": "此项目需要密码验证，请先输入项目密码"},
            )

        # Redis 缓存：命中 ok=1 直接放行；命中 ok=0 直接拒；未命中调 verify_password。
        # NullRedis 场景下缓存都是 miss，每次都会走 bcrypt——本地开发可接受。
        import hashlib
        from backend.db.redis_client import get_redis

        key_hash = hashlib.sha256(project_key.encode("utf-8")).hexdigest()[:32]
        cache_key = f"proj_key:{project}:{key_hash}"
        cached = None
        try:
            cached = get_redis().get(cache_key)
        except Exception:
            cached = None

        if cached == "1":
            pass  # 缓存命中 → 通过
        elif cached == "0":
            return JSONResponse(status_code=403, content={"detail": "项目密码错误"})
        else:
            ok = project_manager.verify_password(project, project_key)
            try:
                get_redis().setex(cache_key, 15 * 60, "1" if ok else "0")
            except Exception:
                pass
            if not ok:
                return JSONResponse(status_code=403, content={"detail": "项目密码错误"})

    return await call_next(request)


# ---- 异步 DB 初始化（aitestpilot 的 SQLite 异步引擎）------------------------
@app.on_event("startup")
async def startup():
    from backend.db import init_db
    from backend.aitestpilot.db_executor import init_runner
    await init_db()
    init_runner()
    # 修复清单#8：清理服务重启遗留的 QUEUED/RUNNING 执行（任务句柄随进程丢失，不清理会永久卡死）
    try:
        from backend.aitestpilot.db_executor import cleanup_interrupted_runs
        interrupted_runs = await cleanup_interrupted_runs()
        if interrupted_runs:
            _http_log.warning(
                "[startup] interrupted atp runs marked BLOCKED: %s", interrupted_runs,
            )
    except Exception:
        _http_log.exception("[startup] cleanup_interrupted_runs failed")
    # 虚拟文件夹路径修复（历史遗留）：旧版把 "uploads://proj" 归一化成带盘符的
    # 畸形形态，导致目录统计恒为 0。就地修正路径字符串（幂等，不动任何文件内容）。
    try:
        from backend.core.folders import repair_legacy_virtual_paths
        fixed = repair_legacy_virtual_paths()
        for project, old, new in fixed.get("repaired", []):
            _http_log.warning(
                "[startup] virtual folder path repaired: %s %s -> %s", project, old, new,
            )
    except Exception:
        _http_log.exception("[startup] repair_legacy_virtual_paths failed")
    # bug单#19：清理服务重启遗留的「僵尸生成中」批次（running 单元 → failed，可继续生成）
    try:
        from backend.services import batch_service
        cleaned = batch_service.cleanup_interrupted_batches()
        if cleaned:
            for item in cleaned:
                _http_log.warning(
                    "[startup] interrupted batch cleaned: %s/%s %s (%s units)",
                    item["project"], item["kind"], item["batch_name"], item["interrupted_units"],
                )
    except Exception:
        _http_log.exception("[startup] cleanup_interrupted_batches failed")


app.include_router(router, prefix="/api")
app.include_router(atp_router, prefix="/api")
app.include_router(tasks_router, prefix="/api")  # 任务中心聚合（bug单#22）

# ---- ATP 执行产物静态服务（Pilot修复清单#4）----------------------------------
# 截图/视频/trace/报告写入 outputs/aitestpilot/**，产物 URL 形如 /artifacts/...；
# 此前无任何静态挂载导致产物链接全部 404。（K8s PVC 持久化延后，本地先可访问）
from backend.aitestpilot.db_executor import ARTIFACTS_DIR as _atp_artifacts_dir  # noqa: E402
_atp_artifacts_dir.mkdir(parents=True, exist_ok=True)
# 同时挂两条：/artifacts 供本地直连后端；带 APP_ROOT_PATH 前缀的那条供生产
# （nginx 只把 /v2/tc-lapp-casemind/* 转发到后端，前端拼的 /artifacts/... 会被
#  当成前端静态资源命中 SPA fallback → 返回 index.html，图片必然裂）。
app.mount("/artifacts", StaticFiles(directory=str(_atp_artifacts_dir)), name="atp_artifacts")
if _ROOT_PATH:
    app.mount(f"{_ROOT_PATH}/artifacts",
              StaticFiles(directory=str(_atp_artifacts_dir)), name="atp_artifacts_prefixed")

# ---- M4: API v1 开放平台（挂载到 /api/v1；运行时校验开关，改 flag 免重启）----
from fastapi import Depends as _Depends  # noqa: E402
from backend.api.atp_routes._helpers import (  # noqa: E402
    _flag_gate as _atp_flag_gate,
    _require_atp_enabled as _atp_require_enabled,
)
from backend.api.atp_routes.routes_api_v1 import router as v1_router  # noqa: E402
app.include_router(
    v1_router, prefix="/api",
    dependencies=[
        _Depends(_atp_require_enabled),
        _Depends(_atp_flag_gate("enable_atp_api_platform")),
    ],
)


@app.get("/")
def root():
    return {"app": settings.app_name, "ok": True, "api": "/api"}


# ---- K8s 探针 ---------------------------------------------------------------
@app.get("/healthz")
def healthz():
    """Liveness probe：只表示进程存活，不做外部依赖检查，避免 DB / Redis 抖动
    导致 pod 被误 kill。"""
    return {"ok": True}


@app.get("/readyz")
def readyz():
    """Readiness probe：验一次 DB（Redis 若启用一并验），失败返回 503。"""
    from sqlalchemy import text as _sa_text
    from backend.db.session import get_engine
    try:
        with get_engine().connect() as conn:
            conn.execute(_sa_text("SELECT 1"))
    except Exception as e:
        return JSONResponse(status_code=503, content={"ok": False, "detail": f"db: {e}"})
    # Redis 是 P2 才引入；此处如果模块存在则一并验，不存在跳过
    try:
        from backend.db.redis_client import get_redis  # type: ignore
        get_redis().ping()
    except ModuleNotFoundError:
        pass
    except Exception as e:
        return JSONResponse(status_code=503, content={"ok": False, "detail": f"redis: {e}"})
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0", port=8900, reload=True,
        access_log=False,
    )
