"""
建设工程前期咨询智能分析与报告编制系统 — 本地服务引擎入口（仅绑定 127.0.0.1）。

运行（仓库根目录）：
    python -m engine.app.main
或
    uvicorn engine.app.main:app --host 127.0.0.1 --port 8001
"""
import hmac
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import db, models  # noqa: F401（注册 ORM 模型）
from .config import settings
from .export.router import router as export_router
from .generic.router import router as generic_router
from .materials.router import router as materials_router
from .projects.router import router as projects_router
from .writing.router import router as writing_router

_ALLOWED_ORIGIN_RE = re.compile(
    r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"
    r"|^https?://tauri\.localhost$|^tauri://localhost$"
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    db.create_tables()
    yield


app = FastAPI(
    title="建设工程前期咨询智能分析与报告编制系统引擎",
    version="1.7.0",
    lifespan=_lifespan,
)

# 1. DNS Rebinding 防护：仅允许本机回环 Host（及 pytest TestClient 的 testserver）
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
)

# 2. CORS：禁止携带跨站凭据，仅放行本机回环与 Tauri 源（不再于生产硬编码 http://testserver）
_cors_origins = ["http://testserver"] if os.environ.get("PYTEST_CURRENT_TEST") else []
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_origin_regex=_ALLOWED_ORIGIN_RE.pattern,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _local_security_guard(request: Request, call_next):
    """前置安全拦截：阻断跨站简单 POST CSRF 并在配置 ENGINE_AUTH_TOKEN 时强制鉴权。"""
    path = request.url.path
    # 放行预检请求交由 CORSMiddleware 处理
    if request.method == "OPTIONS":
        return await call_next(request)

    # 拦截非白名单 Origin（在路由执行前拒绝跨站 no-cors/简单 POST）
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        is_allowed_origin = bool(_ALLOWED_ORIGIN_RE.match(origin)) or (
            bool(os.environ.get("PYTEST_CURRENT_TEST")) and origin == "http://testserver"
        )
        if not is_allowed_origin:
            return JSONResponse(status_code=403, content={"detail": "拒绝跨站来源访问本地引擎"})

    # 放行健康检查与静态首页资源
    if path == "/health" or (
        request.method == "GET" and (path in ("/", "/index.html") or path.startswith("/assets/"))
    ):
        return await call_next(request)

    expected_token = (os.environ.get("ENGINE_AUTH_TOKEN") or "").strip()
    if expected_token:
        supplied = (request.headers.get("x-engine-token") or "").strip()
        if not supplied:
            auth_hdr = (request.headers.get("authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                supplied = auth_hdr[7:].strip()
        if not supplied and request.method == "GET" and path.startswith("/export/download/"):
            supplied = (request.query_params.get("token") or "").strip()
        if not supplied or not hmac.compare_digest(supplied, expected_token):
            return JSONResponse(status_code=401, content={"detail": "本地引擎鉴权失败：缺少或无效的访问令牌"})

    return await call_next(request)


app.include_router(projects_router)
app.include_router(materials_router)
app.include_router(generic_router)
app.include_router(writing_router)
app.include_router(export_router)

# 兼容测试客户端直接构造（不走 ASGI lifespan 时确保表已就绪）
db.create_tables()


@app.get("/health")
def health():
    """健康检查（携带可选实例 Nonce 供桌面壳层核验身份）。"""
    payload = {"status": "ok", "host": settings.host}
    nonce = (os.environ.get("ENGINE_INSTANCE_NONCE") or "").strip()
    if nonce:
        payload["nonce"] = nonce
    return payload


# ── 本地前端构建产物静态资源托管（仅基于程序绝对路径解析，严禁跟随 CWD）──
_app_root = Path(__file__).resolve().parents[2]
_web_dist_candidates = [
    _app_root / "desktop" / "dist",
    _app_root / "web_dist",
]
_web_dist = next((p for p in _web_dist_candidates if p.is_dir() and (p / "index.html").is_file()), None)
if _web_dist:
    if (_web_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(_web_dist / "assets")), name="assets")

    @app.get("/")
    @app.get("/index.html")
    def serve_index():
        """提供 Web 前端单页应用入口。"""
        return FileResponse(str(_web_dist / "index.html"))


def main() -> None:
    """启动服务。"""
    import argparse
    import uvicorn

    parser = argparse.ArgumentParser(description="建设工程前期咨询智能分析与报告编制系统本地引擎")
    parser.add_argument(
        "--host",
        default=os.environ.get("FAIRYREPORT_HOST", settings.host),
        help="绑定主机地址（默认仅 127.0.0.1）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("FAIRYREPORT_PORT") or os.environ.get("PORT", str(settings.port))),
        help="绑定端口",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="显式允许绑定非回环地址（必须同时设置 ENGINE_AUTH_TOKEN）",
    )
    args = parser.parse_args()

    bind_host = (args.host or "127.0.0.1").strip()
    if bind_host not in _LOOPBACK_HOSTS:
        if not args.allow_remote or not (os.environ.get("ENGINE_AUTH_TOKEN") or "").strip():
            raise SystemExit("安全拒绝：非回环地址监听必须同时指定 --allow-remote 与 ENGINE_AUTH_TOKEN")

    db.create_tables()
    uvicorn.run(
        app,
        host=bind_host,
        port=args.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
