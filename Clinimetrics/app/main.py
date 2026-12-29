import logging
from contextlib import asynccontextmanager, suppress
import asyncio
from .gmail import routes as gmail_routes
from .gmail_sync import poll
from .meta_api import poll_meta, routes as meta_routes
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from .access_control import AccessControl
from .urls import page as app_page
from .settings_api import routes as settings_routes
from .budgets import routes as budget_routes
from .imports import routes as import_routes
from .auth import routes
from .catalog import routes as catalog_routes
from .collaboration import routes as collaboration_routes
from .periods import routes as period_routes
from .recurring import routes as recurring_routes
from .reports import routes as report_routes
from .schedules import routes as schedule_routes
from .history import routes as history_routes
from .expenses import Forbidden, Conflict
from pymysql import IntegrityError
from .database import ROOT, check_database

log = logging.getLogger("uvicorn.error")


def error(status, code):
    return JSONResponse({"data": None, "error": {"code": code}}, status_code=status)


class WebAssets(StaticFiles):
    # El Registro de Windows puede asociar .js a text/plain en una cuenta específica.
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if isinstance(response, FileResponse):
            if path.lower().endswith(".js"):
                response.headers["Content-Type"] = "text/javascript; charset=utf-8"
            elif path.lower().endswith(".css"):
                response.headers["Content-Type"] = "text/css; charset=utf-8"
            response.headers["Cache-Control"] = "no-cache"
        return response


def redact_callback(record):
    if isinstance(record.args,tuple) and len(record.args)==5 and str(record.args[2]).partition("?")[0].endswith("/api/gmail/callback"):
        record.args=(*record.args[:2],str(record.args[2]).partition("?")[0],*record.args[3:])
    return True


logging.getLogger("uvicorn.access").addFilter(redact_callback)


def create_app(cfg):
    @asynccontextmanager
    async def lifespan(app):
        workers = []
        if cfg.env!="test" and cfg.db_password.get_secret_value():
            workers = [asyncio.create_task(task(cfg)) for task in (poll,poll_meta)]
        try:
            yield
        finally:
            for worker in workers:
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker

    api = FastAPI(title="CliniMetrics",root_path=cfg.root_path,lifespan=lifespan,openapi_url=None if cfg.env=="production" else "/openapi.json")
    api.add_middleware(AccessControl,cfg=cfg)

    api.mount("/modules",WebAssets(directory=ROOT/"app"/"modules"))
    api.include_router(routes(cfg))
    api.include_router(settings_routes(cfg))
    api.include_router(gmail_routes(cfg))
    api.include_router(meta_routes(cfg))
    api.include_router(import_routes(cfg))
    api.include_router(budget_routes(cfg))
    api.include_router(schedule_routes(cfg))
    api.include_router(report_routes(cfg))
    api.include_router(recurring_routes(cfg))
    api.include_router(period_routes(cfg))
    api.include_router(collaboration_routes(cfg))
    api.include_router(catalog_routes(cfg))
    api.include_router(history_routes(cfg))

    @api.get("/",include_in_schema=False)
    def home():
        return app_page(cfg,"home.html")

    @api.get("/access",include_in_schema=False)
    def access():
        return app_page(cfg,"access.html")

    @api.exception_handler(Forbidden)
    async def forbidden(request, exc):
        return error(403,"FORBIDDEN")

    @api.exception_handler(Conflict)
    async def conflict(request, exc):
        return error(409,str(exc))

    @api.exception_handler(IntegrityError)
    async def integrity(request, exc):
        return error(409,"DUPLICATE" if exc.args[0]==1062 else "INTEGRITY_ERROR")

    @api.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(exc.status_code, f"HTTP_{exc.status_code}")

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return error(422, "INVALID_INPUT")

    @api.exception_handler(Exception)
    async def unexpected(request, exc):
        log.error("Error interno %s", type(exc).__name__)
        return error(500, "INTERNAL_ERROR")

    @api.get("/api/health")
    def health():
        return {"data": {"status": "ok", "date": datetime.now(
            ZoneInfo("America/Santiago")).date()}, "error": None}

    @api.get("/api/ready")
    def ready():
        try:
            if not check_database(cfg):
                return error(503, "MIGRATIONS_PENDING")
        except Exception as exc:
            log.error("Base no disponible %s %s", uuid4(), type(exc).__name__)
            return error(503, "DB_UNAVAILABLE")
        return {"data": {"status": "ready"}, "error": None}

    if cfg.demo and cfg.env != "production":
        peers = set()

        @api.websocket("/demo/ws")
        async def changes(ws: WebSocket):
            if (ws.url.hostname not in {"localhost", "127.0.0.1", "testserver"} or
                    ws.headers.get("origin") != "http://" + ws.headers.get("host", "")):
                await ws.close(code=1008)
                return
            await ws.accept()
            peers.add(ws)
            try:
                while True:
                    payload = await ws.receive_text()
                    if len(payload) > 65536:
                        await ws.close(code=1009)
                        break
                    for peer in peers.copy() - {ws}:
                        try:
                            await peer.send_text(payload)
                        except (OSError, RuntimeError):
                            peers.discard(peer)
            except WebSocketDisconnect:
                pass
            finally:
                peers.discard(ws)

        demo = ROOT / "demo"

        @api.get("/demo/", response_class=HTMLResponse, include_in_schema=False)
        def prototype(native: str | None = None):
            page = (demo / "index.html").read_text(encoding="utf-8")
            if native is None and all((demo / f"vendor/tabulator.min.{ext}").is_file()
                                      for ext in ("js", "css")):
                page = page.replace("<!-- vendor-css -->", '<link rel="stylesheet" href="vendor/tabulator.min.css">')
                page = page.replace("<!-- vendor-js -->", '<script src="vendor/tabulator.min.js"></script>')
            return page.replace("__CF_ROOT__",cfg.root_path)

        api.mount("/demo", WebAssets(directory=demo))

    return api
