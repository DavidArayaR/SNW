"""Montaje local, sin compartir credenciales de SNW con CliniMetrics."""
import asyncio
from contextlib import AsyncExitStack
import logging
import os
from pathlib import Path

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse

PREFIJO = "/clinimetrics"
log = logging.getLogger("uvicorn.error")


class ConfiguracionPendiente(Exception):
    """Motivos de inicio que pueden registrarse sin exponer secretos."""


def configuracion():
    from pydantic import SecretStr
    from .app.configuration import runtime, public_origin
    from .app.database import Settings, check_database

    cfg = Settings.from_env()
    if cfg.db_name.casefold() == os.getenv("DB_NOMBRE", "snw_base").casefold():
        raise ConfiguracionPendiente("CliniMetrics requiere su propia base")
    # Misma clave local protegida por Windows que utiliza el inicio independiente.
    if (os.name == "nt" and os.getenv("LOCALAPPDATA") and cfg.env == "development"
            and cfg.db_host in ("localhost", "127.0.0.1") and cfg.db_port == 3306
            and cfg.db_name == "clinicas_finanzas" and cfg.db_user == "clinicas_app"
            and not cfg.db_password.get_secret_value()):
        from .app.secrets import dpapi
        archivo = Path(os.environ["LOCALAPPDATA"]) / "ClinicasFinanzas" / "db.protected"
        if archivo.is_file():
            cfg.db_password = SecretStr(dpapi(archivo.read_bytes(), True).decode("ascii"))
    if not cfg.db_password.get_secret_value():
        raise ConfiguracionPendiente("Falta la credencial de CliniMetrics")
    if not check_database(cfg):
        raise ConfiguracionPendiente("Faltan migraciones de CliniMetrics")
    cfg = runtime(cfg)
    cfg.root_path = PREFIJO
    cfg.demo = False
    if cfg.env == "development" and cfg.public_url.rstrip("/") in (
        "http://127.0.0.1:8010", "http://localhost:8010"
    ):
        cfg.public_url = "http://127.0.0.1:8000"
    cfg.public_url = public_origin(cfg.public_url, cfg.env)
    return cfg


def montar(snw):
    aplicacion = None
    ciclo = AsyncExitStack()

    @snw.on_event("startup")
    async def iniciar():
        nonlocal aplicacion
        try:
            from .app.main import create_app
            cfg = await asyncio.to_thread(configuracion)
            api = create_app(cfg)
            # FastAPI no inicia el lifespan de las subaplicaciones montadas.
            await ciclo.enter_async_context(api.router.lifespan_context(api))
            aplicacion = api
        except ConfiguracionPendiente as exc:
            log.error("CliniMetrics no disponible. %s", exc)
        except Exception as exc:
            log.error("CliniMetrics no disponible (%s). Revisa dependencias, conexión, "
                      "migraciones, clave y origen público de CliniMetrics.", type(exc).__name__)

    @snw.on_event("shutdown")
    async def cerrar():
        nonlocal aplicacion
        aplicacion = None
        await ciclo.aclose()

    @snw.get(PREFIJO, include_in_schema=False)
    async def entrada():
        return RedirectResponse(PREFIJO + "/", status_code=308)

    async def atender(scope, receive, send):
        if aplicacion is None:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1013})
            return await JSONResponse({"detail": "CliniMetrics no está disponible. "
                                       "Revisa el registro de inicio."}, 503)(scope, receive, send)
        headers = [(k, v) for k, v in scope["headers"]
                   if k.lower() not in (b"authorization", b"cookie")]
        token = HTTPConnection(scope).cookies.get("cf_session")
        if token and token.isascii() and all(c.isalnum() or c in "_-" for c in token):
            headers.append((b"cookie", b"cf_session=" + token.encode("ascii")))
        await aplicacion(dict(scope, headers=headers), receive, send)

    snw.mount(PREFIJO, atender)
