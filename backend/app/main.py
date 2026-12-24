from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import sqlite3

from .config import APP_NAME, APP_VERSION, FRONTEND_DIST, AppConfig, pointer_file_path
from .db import Database, translate_db_error
from .events import EventBroker
from .utils import AppError, ensure_within, utc_now
from .services.data_manager import DataManager
from .services.document_service import DocumentService
from .services.exporter import ExportService
from .services.glossary import GlossaryService
from .services.model_manager import ModelManager
from .services.reader_service import ReaderService
from .services.settings_service import SettingsService
from .services.worker import BackgroundWorker
from .services.ocr_service import GLMOCRService
from .services.layout_service import LayoutService
from .services.instance_guard import DataDirInstanceGuard, InstanceLockError, resolve_actual_listen_port

from .api import routes_core, routes_reader, routes_system

logger = logging.getLogger("academic_translator")


def _setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in logger.handlers):
        fh = RotatingFileHandler(log_dir / "backend.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(fh)
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
        logger.addHandler(sh)


def create_app(config: AppConfig | None = None) -> FastAPI:
    config = config or AppConfig.from_env()
    config.paths.ensure()
    _setup_logging(config.paths.logs_dir)

    db = Database(config.paths.db_file)
    db.init_schema()
    try:
        from .services.document_service import recompute_document_stats as _recompute_stats

        with db.connect(write=True) as _c:
            for _r in _c.execute("SELECT id FROM documents WHERE deleted_at IS NULL").fetchall():
                _recompute_stats(_c, _r[0])
    except Exception:
        pass
    integrity = db.integrity_check()
    if not integrity["ok"]:
        # Do not silently overwrite or run against a corrupt database.
        raise RuntimeError(
            f"数据库完整性检查未通过，为保护数据应用未启动。请使用数据目录 backups 中的备份恢复。详情: {integrity['errors']}"
        )

    broker = EventBroker()
    settings = SettingsService(db)
    glossary = GlossaryService(db)
    doc_service = DocumentService(db, config.paths, config, broker)
    # Bound after worker creation below.
    reader_service = ReaderService(db, broker)
    model_manager = ModelManager(config.paths, db, settings, broker)
    export_service = ExportService(db, doc_service, config.paths)
    worker = BackgroundWorker(
        db, config.paths, config, settings, model_manager, glossary, reader_service, doc_service, broker
    )
    pf = config.pointer_file if config.pointer_file is not None else pointer_file_path()
    allow_switch = True if config.pointer_file is not None else (not config.locked_by_env)
    doc_service.on_jobs_changed = worker.notify_work_changed
    ocr_service = GLMOCRService(config.paths, model_manager, broker)
    layout_service = LayoutService(db, config.paths, model_manager, reader_service, doc_service, ocr_service, broker)
    instance_guard = DataDirInstanceGuard(config.paths.root)
    data_manager = DataManager(
        config,
        db,
        worker,
        model_manager,
        export_service=export_service,
        broker=broker,
        pointer_path=pf,
        allow_pointer_switch=allow_switch,
    )
    data_manager.extra_rebinders = [layout_service, ocr_service, instance_guard]
    data_manager.ocr_service = ocr_service
    data_manager.layout_service = layout_service

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Acquire exclusive per-data-dir lock BEFORE any task recovery or worker loop so two
        # backends can never run against the same library simultaneously.
        listen_port = resolve_actual_listen_port(config.port)
        try:
            instance_guard.acquire(listen_port)
        except InstanceLockError as exc:
            logger.error("Refusing duplicate backend on data dir: %s", exc)
            raise RuntimeError(str(exc)) from exc
        app.state.listen_port = listen_port
        warmup_task: asyncio.Task | None = None
        try:
            # Startup: recover interrupted tasks and begin worker loops.
            worker._loop = asyncio.get_running_loop()
            model_manager.on_ready = worker.notify_model_ready
            if config.auto_start_worker:
                await worker.start()
            if config.warmup_model and config.auto_start_worker:

                async def warm():
                    try:
                        ok, _ = await model_manager.ensure_available_for_worker()
                        if ok:
                            await worker.notify_model_ready()
                    except Exception as exc:
                        logger.warning("Model warm-up skipped/failed: %s", exc)

                warmup_task = asyncio.create_task(warm(), name="model-warmup")
            yield
        finally:
            model_manager._shutting_down = True
            layout_service._shutting_down = True
            try:
                model_manager._cancel_event.set() if model_manager._cancel_event is not None else None
            except Exception:
                pass
            try:
                await layout_service.shutdown()
            except Exception:
                pass
            await worker.stop()
            if warmup_task is not None and not warmup_task.done():
                warmup_task.cancel()
                try:
                    await warmup_task
                except Exception:
                    pass
            try:
                await asyncio.wait_for(model_manager.shutdown(), timeout=15.0)
            except Exception as exc:
                logger.warning("Model shutdown timed out or failed: %s", exc)
            try:
                await asyncio.wait_for(ocr_service.shutdown(), timeout=10.0)
            except Exception as exc:
                logger.warning("OCR service shutdown timed out/failed: %s", exc)
            try:
                db.checkpoint()
            except Exception:
                pass
            instance_guard.release()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    # Attach state explicitly.
    app.state.config = config
    app.state.db = db
    app.state.broker = broker
    app.state.settings = settings
    app.state.glossary = glossary
    app.state.doc_service = doc_service
    app.state.reader_service = reader_service
    app.state.model_manager = model_manager
    app.state.worker = worker
    app.state.export_service = export_service
    app.state.data_manager = data_manager
    app.state.ocr_service = ocr_service
    app.state.layout_service = layout_service

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
        expose_headers=["Content-Disposition", "Content-Length"],
        max_age=600,
    )

    ALLOWED_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}

    @app.middleware("http")
    async def security_and_maintenance_middleware(request: Request, call_next):
        path = request.url.path

        # DNS rebinding / CSRF protection for local API.
        host_header = request.headers.get("host", "")
        host_name = urlsplit(f"//{host_header}").hostname or ""
        if host_name.lower() not in ALLOWED_LOCAL_HOSTS and not host_name.lower().endswith(".localhost"):
            return JSONResponse(
                status_code=403,
                content={"detail": "拒绝非本机 Host 访问（已启用本地 DNS 重绑定防护）。", "code": "FORBIDDEN_HOST"},
            )
        origin = request.headers.get("origin")
        if origin and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            oh = (urlsplit(origin).hostname or "").lower()
            if oh not in ALLOWED_LOCAL_HOSTS and not oh.endswith(".localhost"):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "拒绝来自外部网站的跨站请求。", "code": "FORBIDDEN_ORIGIN"},
                )

        # Maintenance gate: allow status/health/SSE/static, pause data reads & writes with clear message.
        dm: DataManager = request.app.state.data_manager
        if dm.maintenance_active:
            allowed_prefixes = ("/api/health", "/api/model/status", "/api/data/storage", "/api/events")
            if path.startswith("/api/") and not any(path.startswith(p) for p in allowed_prefixes):
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": f"{dm.maintenance_reason or '数据维护进行中'}，请稍候自动重试。",
                        "code": "DATA_MAINTENANCE",
                    },
                    headers={"Retry-After": "2"},
                )

        track_write = (
            request.method in ("POST", "PUT", "PATCH", "DELETE")
            and path.startswith("/api/")
            and not path.startswith("/api/data/")
        )
        if track_write:
            dm.api_write_started()
        try:
            response = await call_next(request)
        finally:
            if track_write:
                dm.api_write_finished()

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    # Error handlers.
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        errs = []
        for e in exc.errors()[:8]:
            loc = ".".join(str(x) for x in e.get("loc", []) if x != "body")
            errs.append({"field": loc, "message": e.get("msg", "格式不正确")})
        return JSONResponse(
            status_code=422,
            content={"detail": "提交的信息格式不正确，请检查输入。", "code": "VALIDATION_ERROR", "details": errs},
        )

    @app.exception_handler(sqlite3.IntegrityError)
    async def handle_integrity_error(request: Request, exc: sqlite3.IntegrityError):
        text = str(exc)
        if "UNIQUE" in text.upper():
            msg = "名称或记录已存在（可能存在重名），请修改后重试。"
        elif "FOREIGN KEY" in text.upper():
            msg = "关联数据已发生变化（例如目标文件夹已被删除），请刷新后重试。"
        else:
            msg = "数据约束检查未通过，操作已回滚，原有数据未受影响。"
        return JSONResponse(status_code=409, content={"detail": msg, "code": "DB_INTEGRITY_CONFLICT"})

    @app.exception_handler(sqlite3.OperationalError)
    async def handle_operational_error(request: Request, exc: sqlite3.OperationalError):
        app_err = translate_db_error(exc)
        logger.warning("SQLite operational error: %s", exc)
        return JSONResponse(status_code=app_err.status_code, content=app_err.to_dict())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={
                "detail": "服务器内部出现异常，已保存的数据不会丢失。请稍后重试。",
                "code": "INTERNAL_ERROR",
            },
        )

    app.include_router(routes_core.router, prefix="/api")
    app.include_router(routes_reader.router, prefix="/api")
    app.include_router(routes_system.router, prefix="/api")

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def api_not_found(rest: str):
        return JSONResponse(status_code=404, content={"detail": f"接口不存在：/api/{rest}", "code": "API_NOT_FOUND"})

    # Serve built frontend with SPA fallback when dist exists.
    dist_dir = Path(FRONTEND_DIST)
    if dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "接口不存在", "code": "API_NOT_FOUND"})
            candidate = (dist_dir / full_path).resolve()
            try:
                ensure_within(candidate, dist_dir)
                if full_path and candidate.is_file():
                    return FileResponse(str(candidate))
            except ValueError:
                return JSONResponse(status_code=403, content={"detail": "禁止访问该路径"})
            index_file = dist_dir / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file), headers={"Cache-Control": "no-cache"})
            return JSONResponse(
                status_code=503,
                content={"detail": "前端资源尚未构建，请在项目目录运行 npm run build 或使用 ./start.sh 启动。"},
            )

    return app

