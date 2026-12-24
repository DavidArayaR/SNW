import asyncio

import datetime
from decimal import Decimal
import contextvars
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
import csv as _csv
import hashlib
import math
import html as _html
import io as _io
import zipfile as _zipfile
import xml.etree.ElementTree as _etree
import json
import random
import re
import secrets
import shutil
import sys
import threading
import time
import unicodedata
import urllib.parse
import uuid
from pathlib import Path
from typing import Literal

import smtplib
import ssl

import httpx
from snw.whatsapp import audio_transcripcion
from snw.whatsapp import consultas_ventana, respuestas_manuales
from snw.reportes import estadisticas_envio
from snw.whatsapp.intenciones_call_center import (detectar_automatizacion, es_pregunta_de_precio,
                                    frase_bot_valida, patrones_bot_configurados,
                                    patrones_configurados, tipo_consulta_entrante)
from snw.mensajeria import reservas_programadas, simulacion_envio
import pymysql
from fastapi import (BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException,
                     Query, Request, UploadFile, status)
from fastapi.responses import HTMLResponse, PlainTextResponse, FileResponse, Response, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from snw.seguridad.credenciales import credencial_deshabilitada, es_hash_legacy, hash_clave, verificar_clave
from starlette.datastructures import UploadFile as ArchivoMultipart

from db import (
    conectar, entorno_valido, log_error, instalar_registro_errores, accion_de_error, LOGS_DIR, TIPO_LOG,
    registrar_resultado_csv_remoto,
    nombre_base, columnas_tabla, columna_existe,
    tabla_pacientes, asegurar_tabla_config, config_all, config_get, config_set,
    agregar_numero_prueba_ambos, quitar_numero_prueba_ambos,
    CONFIG_DEFAULTS,
    ROLES_USUARIO, PERMISOS_VALIDOS, PERMISOS_BASICOS, MAX_DESARROLLADORES,
    usuarios_listar, usuario_buscar, usuario_crear, usuario_actualizar, usuario_borrar,
    usuario_cambiar_clave, contar_desarrolladores,
    usuario_por_recuperacion, usuario_set_correo_recuperacion, correo_en_uso,
    reset_crear, reset_estado, reset_consumir,
    invite_crear, invite_estado, invite_consumir,
    auditoria_registrar, auditoria_listar,
)
from snw.mensajeria.motor_envio import (obtener_canal, MotorApiOficial, ResultadoEnvioIncierto,
                         FalloInfraestructuraDespacho)
from snw.whatsapp.whatsapp_channels import (CENTROS, catalogo_centros, claves_centro, credenciales_centro,
                               mismo_centro, codigo_centro_canonico,
                               app_id_centro, listar_canales, resolver_centro, resolver_phone_id,
                               emisor_webhook_actual)
from snw.whatsapp.whatsapp_channel_verification import verificar_canal_meta
from snw.whatsapp import whatsapp_service
from snw.mensajeria.plantilla_media import (MAX_MEDIA_BYTES, descargar_media_meta, guardar_media,
                            guardar_media_importada, obtener_media, ruta_media)
from snw.mensajeria.plantilla_revision import (MAX_CUERPO, presentar_plantilla, variables_del_cuerpo,
                               componentes_para_vista, version_opciones)
from snw.mensajeria.groq_service import consumir_cuota, generar_borrador, validar_instruccion
from snw.whatsapp.wa_rate_limit import gobernador as wa_gobernador
from snw.whatsapp.wa_dispatch_limit import (estados as estados_despacho, politica as politica_despacho,
                               limpiar_pares_vencidos)
from snw.whatsapp.whatsapp_service import (WhatsAppService, EnvioInterrumpido,
                              es_mensaje_interes, etiquetas_automaticas)
from snw.whatsapp.whatsapp_webhook import router as whatsapp_router
from snw.seguridad.supresion import (asegurar_tabla_supresion, reintentar_pendientes,
                      esta_suprimido, es_exento, es_numero_prueba,
                      eliminacion_simulada_activa, oferta_eliminacion_enviada,
                      resumen_supresion, esta_de_baja,
                      migrar_huellas_baja_existentes)
from snw.infraestructura.config_service import config_correo as _config_correo, enviar_correo as _enviar_correo, armar_mensaje as _armar_mensaje, leer_config, url_base
from routes.schemas import (
    ActivarCuentaIn, ClavePropiaIn, ConfigIn, ConfigTodoIn,
    CorreoRecuperacionIn, EnvioIn, AreaIn, AreaRenombrarIn,
    InvitarIn, LoginIn, OlvideIn,
    PlantillaIn, SincronizarPlantillasIn, GenerarPlantillaIAIn, PruebaWAIn, ResetIn, RolAreaIn, UsuarioUpdIn,
    RechazoPlantillaIn, PlantillaPreviaIn, PruebaPlantillaIn,
)
from snw.pacientes.telefono import normalizar_telefono
from snw.pacientes import servicio_areas, sincronizar_estados
from snw.reagendamiento import paciente_reagendar
from snw.reagendamiento import reagendar_batches
from snw.reservo import reservo_pacientes, citas_usuario
from snw.rendimiento import freno_masivo, loop_metricas, procesamiento
from snw.mensajeria import cola
from snw.mensajeria.resultados import Resultados
from snw.infraestructura import rendimiento as limites, procesos
import db as almacenamiento
from snw.reservo import recuperacion_pacientes
from snw.reservo import reservo_bases
from snw.seguridad import retencion_datos
from snw.extras import prepago
from routes import prepago as rutas_prepago
from snw.reservo.reservo_catalogo import (
    RESERVO_CLINICAS, CLAVES_TOKEN as CLAVES_TOKEN_RESERVO,
    clave_estado_atendido as clave_estado_atendido_reservo,
    clave_estado_verificado as clave_estado_verificado_reservo,
    clave_token as clave_token_reservo,
)
from snw.pacientes.servicio_areas import CSV_MAX_BYTES
from routes import auth, configuracion, estadisticas as rutas_estadisticas
from routes import notificaciones, pacientes, plantillas, usuarios, areas
from routes import pacientes_reservo as rutas_pacientes_reservo

BASE_DIR = Path(__file__).resolve().parent.parent

DATA_FILE = BASE_DIR / "data" / "plantillas.json"
FRONTEND_DIR = BASE_DIR / "frontend"


app = FastAPI(
    title="SNW - API de Notificaciones WhatsApp",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
from snw.reportes import clinimetrics, costos as costos_wa
from routes import clinimetrics as rutas_cm
from snw.reportes.service_pricing import clasificar_entregas_servicio, validar_periodos
app.include_router(whatsapp_router)

_documentacion_basic = HTTPBasic(auto_error=False)


def _migrar_clave_legacy(usuario: dict, clave: str, guardado: str) -> None:
    if not es_hash_legacy(guardado):
        return
    nuevo = hash_clave(clave)
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("UPDATE usuarios SET clave_hash=%s WHERE usuario=%s AND activo=1 AND clave_hash=%s",
                    (nuevo, usuario["usuario"], guardado))
        if cur.rowcount != 1:
            raise HTTPException(401, detail="Vuelve a iniciar sesión con tu contraseña actual.")
        conn.commit()


def exigir_desarrollador_documentacion(
        credenciales: HTTPBasicCredentials | None = Depends(_documentacion_basic)):
    """Protege Swagger, ReDoc y el esquema OpenAPI con credenciales dev."""
    if credenciales is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Inicia sesión con una cuenta desarrollador para ver la documentación.",
            headers={"WWW-Authenticate": 'Basic realm="Documentación API"'},
        )
    usuario = usuario_buscar(credenciales.username.strip().lower())
    guardado = (usuario or {}).get("clave_hash") or ""
    if (usuario is None or not usuario.get("activo", True)
            or usuario.get("rol") != "desarrollador"
            or not verificar_clave(credenciales.password, guardado)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La documentación es exclusiva de cuentas desarrollador activas.",
        )
    _migrar_clave_legacy(usuario, credenciales.password, guardado)
    return usuario


@app.get("/openapi.json", include_in_schema=False)
def esquema_openapi(_dev: dict = Depends(exigir_desarrollador_documentacion)):
    return app.openapi()


@app.get("/docs", include_in_schema=False, response_class=HTMLResponse)
def documentacion_swagger(_dev: dict = Depends(exigir_desarrollador_documentacion)):
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=f"{app.title} - Swagger UI",
        swagger_ui_parameters={"persistAuthorization": True},
    )


@app.get("/redoc", include_in_schema=False, response_class=HTMLResponse)
def documentacion_redoc(_dev: dict = Depends(exigir_desarrollador_documentacion)):
    return get_redoc_html(
        openapi_url="/openapi.json",
        title=f"{app.title} - ReDoc",
    )


# Crea/siembra la tabla `configuracion` al arrancar
if not procesos.secundario and __name__ != "__mp_main__":
    asegurar_tabla_config()


@app.middleware("http")
async def sin_cache(request, call_next):
    try:
        respuesta = await call_next(request)
    except Exception as e:
        # Cualquier error no controlado de una ruta queda en consola.
        log_error(f"{request.method} {request.url.path}", e)
        raise
    respuesta.headers["Cache-Control"] = "no-store"
    return respuesta


_RUTA_IMPORTACION_REAGENDAR = "/api/v1/paciente-reagendar/importar-csv"
_CABECERAS_CSV_PERMITIDAS = {"authorization", "content-type"}


def _log_importacion_csv(request: Request, codigo: str, *, estado: int | None = None,
                         detalle: str = "", exc: BaseException | None = None) -> None:
    """Diagnóstico de la integración sin token, contenido CSV ni datos del paciente."""
    request.state.csv_error_logeado = True
    partes = [f"importación CSV remota: {codigo}"]
    if estado is not None:
        partes.append(f"HTTP {estado}")
    if detalle:
        partes.append(detalle)
    log_error(" | ".join(partes), exc, solo_tipo=exc is not None, tipo_archivo=codigo)


@app.middleware("http")
async def cors_importacion_reagendar(request: Request, call_next):
    """CORS limitado al CSV del CRM; no concede acceso sin el Bearer propio."""
    if request.url.path != _RUTA_IMPORTACION_REAGENDAR:
        return await call_next(request)
    origen = request.headers.get("origin", "")
    configurado = str(config_get("reagendar_cors_origen") or "").strip()
    permitido = bool(origen and configurado and origen == configurado)
    if request.method == "OPTIONS":
        solicitadas = {h.strip().lower() for h in request.headers.get(
            "access-control-request-headers", "").split(",") if h.strip()}
        if (not permitido or request.headers.get("access-control-request-method") != "POST"
                or not solicitadas.issubset(_CABECERAS_CSV_PERMITIDAS)):
            _log_importacion_csv(request, "CORS_RECHAZADO", estado=403)
            return Response(status_code=403, headers={"Cache-Control": "no-store"})
        return Response(status_code=204, headers={
            "Access-Control-Allow-Origin": origen,
            "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
            "Cache-Control": "no-store",
        })
    if origen and not permitido:
        log_error("importación CSV remota: CORS_ORIGEN_NO_PERMITIDO")
    respuesta = await call_next(request)
    if respuesta.status_code >= 400 and not getattr(request.state, "csv_error_logeado", False):
        # Incluye errores de validación de FastAPI previos a ejecutar la ruta,
        # por ejemplo cuando falta el archivo obligatorio.
        _log_importacion_csv(request, "SOLICITUD_RECHAZADA", estado=respuesta.status_code)
    if permitido:
        respuesta.headers["Access-Control-Allow-Origin"] = origen
        respuesta.headers["Vary"] = "Origin"
    return respuesta


@app.middleware("http")
async def contexto_accion_errores(request: Request, call_next):
    """Vincula los fallos a la ruta HTTP sin registrar tokens ni parámetros."""
    def accion():
        ruta = request.scope.get("route")
        plantilla = getattr(ruta, "path", None)
        return f"HTTP {request.method} {plantilla or '(ruta no resuelta)'}"

    with accion_de_error(accion):
        return await call_next(request)


MAX_TEXTO_PLANTILLA = MAX_CUERPO  # representación común de preview y envío
CATEGORIAS_TEMPLATE = ("UTILITY", "MARKETING", "AUTHENTICATION")  # categorías válidas de Meta
# Estados de plantilla en los que sí se puede editar/guardar/eliminar:
# aprobada, rechazada, pausada o deshabilitada. Meta permite editar PAUSED y
# DISABLED; al reenviarlas vuelven a revisión. PENDING queda de solo lectura.
# Solo APPROVED se puede usar para enviar mensajes.
ESTADOS_TEMPLATE_EDITABLES = ("APPROVED", "REJECTED", "PAUSED", "DISABLED")


def _mensaje_estado_meta_no_enviable(estado: str | None, accion: str = "enviar") -> str:
    if estado == "PAUSED":
        return f"Meta pausó esta plantilla; no se puede {accion} hasta que vuelva a estar activa."
    if estado == "DISABLED":
        return (f"Meta deshabilitó esta plantilla; no se puede {accion}. "
                "Puedes editarla y reenviarla a revisión.")
    return f"Esta plantilla todavía no fue aprobada por Meta: no se puede {accion}."


def _validar_categoria_template(valor: str | None) -> str:
    """La categoría del template es obligatoria para guardar una plantilla: sin
    ella no se puede registrar en Meta. Devuelve la categoría en mayúsculas."""
    cat = (valor or "").strip().upper()
    if cat not in CATEGORIAS_TEMPLATE:
        raise HTTPException(
            400,
            detail="Selecciona la categoría del template (Utility, Marketing o "
                   "Authentication) para poder guardar la plantilla.",
        )
    return cat

# El aviso de call center se manda automáticamente después de detectar interés.
# El texto predeterminado puede personalizarse por clínica en Configuración;
# el botón abre el número CRM de la clínica que recibió la respuesta.
CALL_CENTER_CLAVE = "call_center"
CALL_CENTER_TEXTO_DEFAULT = (
    "🤖 Mensaje automático: Gracias por tu interés. Pulsa «Ir a call center» "
    "y envía el mensaje preparado para conversar con una persona de nuestro equipo."
)
CALL_CENTER_PLANTILLA_FIJA = {
    "clave": CALL_CENTER_CLAVE,
    "texto": CALL_CENTER_TEXTO_DEFAULT,
    "cc_boton": True,
    "cc_boton_texto": "Ir a call center",
}


SESIONES_FILE = BASE_DIR / "data" / "sesiones.json"

# --- Roles y permisos --------------------------------------------------------
# Hay cuatro roles. `administrador` y `desarrollador` tienen TODOS los permisos de
# forma implícita; la lista `permisos` solo se consulta para `usuario` y `supervisor`.
#   - usuario:       solo ve/hace lo que tenga en `permisos`, acotado a sus areas.
#   - supervisor:    como `usuario`, más la aprobación de envíos en producción de
#                    sus areas (el enrutado por area llega en Fase 3).
#   - administrador: acceso total; puede editar las cuentas de rol `usuario` y
#                    `supervisor` (nunca las de otro admin/dev ni las propias).
#   - desarrollador: acceso total; puede editar rol y permisos de cualquier
#                    cuenta excepto la suya. Máximo MAX_DESARROLLADORES cuentas.
# Las cuentas viven en la tabla `usuarios` (ver db.py).
ROLES = ROLES_USUARIO
ROLES_PRIVILEGIADOS = {"administrador", "desarrollador"}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


def validar_clave_segura(clave: str) -> str | None:
    """Devuelve un mensaje de error si la contraseña no es segura, o None si lo es."""
    if len(clave) < 8:
        return "La contraseña debe tener al menos 8 caracteres."
    if len(clave) > 128:
        return "La contraseña no puede superar los 128 caracteres."
    if not re.search(r"[a-z]", clave):
        return "La contraseña debe incluir al menos una letra minúscula."
    if not re.search(r"[A-Z]", clave):
        return "La contraseña debe incluir al menos una letra mayúscula."
    if not re.search(r"\d", clave):
        return "La contraseña debe incluir al menos un número."
    return None


def _cargar_sesiones() -> dict[str, dict]:
    try:
        datos = json.loads(SESIONES_FILE.read_text(encoding="utf-8"))
        return datos if isinstance(datos, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        log_error(f"_cargar_sesiones: {SESIONES_FILE.name} ilegible", e)
        return {}


def guardar_sesiones() -> None:
    SESIONES_FILE.write_text(
        json.dumps(SESIONES, ensure_ascii=False, indent=2), encoding="utf-8"
    )


SESIONES: dict[str, dict] = _cargar_sesiones()


def permisos_efectivos(usuario: dict) -> list[str]:
    """Permisos reales de una cuenta: todos si el rol es privilegiado."""
    if usuario.get("rol") in ROLES_PRIVILEGIADOS:
        return list(PERMISOS_VALIDOS)
    return [p for p in (usuario.get("permisos") or []) if p in PERMISOS_VALIDOS]


def _sesion_expira_segundos() -> float:
    try:
        horas = float(config_get("sesion_expira_horas", "5") or 0)
    except (TypeError, ValueError):
        horas = 5.0
    return max(0.0, horas) * 3600.0


def _purgar_sesiones_expiradas() -> None:
    """Al arrancar, descarta sesiones que ya llevan más de sesion_expira_horas
    sin actividad (p. ej. quedaron abiertas de una corrida anterior)."""
    expira_seg = _sesion_expira_segundos()
    if not expira_seg:
        return
    ahora = time.time()
    quitadas = False
    for tk, s in list(SESIONES.items()):
        ultima = s.get("actividad") or s.get("creada") or ahora
        if ahora - ultima > expira_seg:
            SESIONES.pop(tk, None)
            quitadas = True
    if quitadas:
        guardar_sesiones()


if not procesos.secundario and __name__ != "__mp_main__":
    _purgar_sesiones_expiradas()


def sesion_actual(request: Request) -> dict:
    authz = request.headers.get("Authorization", "")
    token = authz[7:] if authz.startswith("Bearer ") else ""
    sesion = SESIONES.get(token)
    if not sesion:
        raise HTTPException(401, detail="Sesión no válida. Inicia sesión nuevamente.")

    # Expira sola tras N horas SIN actividad (0 = no expira). Cualquier
    # petición autenticada cuenta como actividad y renueva el plazo; las
    # sesiones cargadas de antes de esta funcionalidad (sin "actividad") no
    # se cierran de golpe: el plazo arranca a contar recién ahora.
    ahora = time.time()
    expira_seg = _sesion_expira_segundos()
    ultima_actividad = sesion.get("actividad") or sesion.get("creada") or ahora
    if expira_seg and (ahora - ultima_actividad) > expira_seg:
        SESIONES.pop(token, None)
        guardar_sesiones()
        raise HTTPException(401, detail="Tu sesión expiró por inactividad. Inicia sesión nuevamente.")
    sesion["actividad"] = ahora
    # El respaldo en disco se actualiza como mucho una vez por minuto por
    # sesión: así un reinicio del servidor no da por inactiva una sesión que
    # en realidad se estaba usando, sin escribir el archivo en cada petición.
    if ahora - (sesion.get("actividad_guardada") or 0) > 60:
        sesion["actividad_guardada"] = ahora
        guardar_sesiones()

    # El archivo de usuarios es la fuente de verdad: al validar cada petición se
    # refrescan rol y permisos, de modo que un cambio del administrador surte
    # efecto de inmediato y una cuenta eliminada queda sin sesión.
    correo = str(sesion.get("usuario", "")).strip().lower()
    if correo:
        u = usuario_buscar(correo)
        if u is None or not u.get("activo", True) or credencial_deshabilitada(u.get("clave_hash") or ""):
            SESIONES.pop(token, None)
            guardar_sesiones()
            raise HTTPException(401, detail="Tu cuenta ya no está disponible. Inicia sesión de nuevo.")
        sesion["rol"] = u.get("rol", "usuario")
        sesion["permisos"] = permisos_efectivos(u)
        sesion["correo_recuperacion"] = u.get("correo_recuperacion", "")
        # Areaes visibles (Fase 2): todas si es privilegiada, solo las
        # asignadas si no. Se refrescan en cada petición, igual que rol y
        # permisos, para que los cambios del administrador apliquen al instante.
        try:
            if sesion["rol"] in ROLES_PRIVILEGIADOS:
                sesion["area_ids"] = servicio_areas.ids_de_areas()
            else:
                _uid = servicio_areas.usuario_id_por_correo(correo)
                sesion["area_ids"] = (
                    servicio_areas.areas_ids_de_usuario(_uid) if _uid else [])
        except Exception as e:
            log_error("sesion_actual: areas", e)
            sesion["area_ids"] = []
    else:
        sesion.setdefault("permisos", list(PERMISOS_VALIDOS)
                          if sesion.get("rol") in ROLES_PRIVILEGIADOS else [])
    return sesion


def tiene_permiso(sesion: dict, permiso: str) -> bool:
    if sesion.get("rol") in ROLES_PRIVILEGIADOS:
        return True
    return permiso in (sesion.get("permisos") or [])


def _envio_requiere_confirmacion(sesion: dict, tipo: str, ambiente: str) -> bool:
    """La confirmación se omite solo con autorización directa explícita."""
    if ambiente != "produccion":
        return False
    return not tiene_permiso(sesion, f"envio_{tipo}_directo")


def exigir(*permisos: str):
    """Dependencia FastAPI: exige al menos uno de los permisos indicados."""
    def dep(sesion: dict = Depends(sesion_actual)) -> dict:
        if not any(tiene_permiso(sesion, p) for p in permisos):
            raise HTTPException(403, detail="No tienes permiso para acceder a esta sección.")
        return sesion
    return dep


def solo_admin(sesion: dict = Depends(sesion_actual)) -> dict:
    """Zona privilegiada: administrador o desarrollador."""
    if sesion.get("rol") not in ROLES_PRIVILEGIADOS:
        raise HTTPException(403, detail="Esta sección requiere rol administrador.")
    return sesion


def solo_dev(sesion: dict = Depends(sesion_actual)) -> dict:
    """Zona exclusiva del rol desarrollador (p. ej. Configuración)."""
    if sesion.get("rol") != "desarrollador":
        raise HTTPException(403, detail="Esta sección es exclusiva del rol desarrollador.")
    return sesion


_NOMBRE_LOG_ERROR = re.compile(
    r"(?:errores|csv-remoto)-(\d{4}-\d{2}-\d{2})"
    r"(?:_(\d{2}-\d{2}-\d{2}-\d{6})-(\d+)(?:-(\d+))?"
    rf"(?:--{TIPO_LOG})?)?\.log\Z")
_LOGS_LOTE_BORRADO = 100
_LOGS_EDAD_MINIMA_SEGUNDOS = 24 * 60 * 60


def borrar_logs_antiguos(sesion: dict = Depends(solo_dev)):
    """Borra como máximo un lote, desde el más antiguo; protege logs recientes."""
    corte = time.time() - _LOGS_EDAD_MINIMA_SEGUNDOS
    candidatos = []
    if not LOGS_DIR.is_dir():
        return {"eliminados": 0, "pendientes": 0, "errores": 0}
    raiz = LOGS_DIR.resolve()
    for ruta in LOGS_DIR.iterdir():
        if not _NOMBRE_LOG_ERROR.fullmatch(ruta.name) or ruta.is_symlink():
            continue
        try:
            if ruta.resolve().parent == raiz and ruta.is_file():
                modificado = ruta.stat().st_mtime
                if modificado <= corte:
                    candidatos.append((modificado, ruta.name, ruta))
        except FileNotFoundError:
            continue
    candidatos.sort(key=lambda item: item[:2])
    eliminados = errores = 0
    for _, _, ruta in candidatos[:_LOGS_LOTE_BORRADO]:
        try:
            # Revalidar: otro proceso puede haber actualizado el archivo al listar.
            if (ruta.is_symlink() or ruta.resolve().parent != raiz
                    or not ruta.is_file() or ruta.stat().st_mtime > corte):
                continue
            ruta.unlink()
            eliminados += 1
        except FileNotFoundError:
            continue
        except OSError as exc:
            errores += 1
            log_error("borrar registros antiguos", exc, solo_tipo=True)
    return {"eliminados": eliminados,
            "pendientes": max(0, len(candidatos) - eliminados), "errores": errores}


def listar_logs_consola(sesion: dict = Depends(solo_dev)):
    """Lista errores y resultados de CSV remoto, sin crear la carpeta."""
    if not LOGS_DIR.is_dir():
        return {"archivos": []}
    archivos = []
    for ruta in LOGS_DIR.iterdir():
        coincidencia = _NOMBRE_LOG_ERROR.fullmatch(ruta.name)
        if not coincidencia or not ruta.is_file():
            continue
        if ruta.resolve().parent != LOGS_DIR.resolve():
            continue
        orden = (coincidencia.group(1), coincidencia.group(2) or "",
                 int(coincidencia.group(4) or 0), int(coincidencia.group(3) or 0))
        archivos.append((orden, {"nombre": ruta.name, "bytes": ruta.stat().st_size}))
    archivos.sort(key=lambda item: item[0], reverse=True)
    return {"archivos": [item[1] for item in archivos]}


def leer_log_consola(nombre: str, sesion: dict = Depends(solo_dev)):
    """Lee el log completo, sin permitir rutas arbitrarias."""
    if not _NOMBRE_LOG_ERROR.fullmatch(nombre):
        raise HTTPException(404, detail="Registro no encontrado.")
    ruta = LOGS_DIR / nombre
    if not ruta.is_file() or ruta.resolve().parent != LOGS_DIR.resolve():
        raise HTTPException(404, detail="Registro no encontrado.")
    try:
        with ruta.open("rb") as archivo:
            tamano = archivo.seek(0, 2)
            archivo.seek(0)
            contenido = archivo.read().decode("utf-8", errors="replace")
    except OSError as exc:
        log_error("leer registro de errores", exc, solo_tipo=True)
        raise HTTPException(500, detail="No se pudo leer el registro.") from None
    return {"nombre": nombre, "contenido": contenido, "truncado": False,
            "bytes": tamano}


def _es_privilegiado(sesion: dict) -> bool:
    return sesion.get("rol") in ROLES_PRIVILEGIADOS


def _exigir_area(sesion: dict, area_id: int) -> dict:
    """Devuelve la area si la sesión puede operar en ella (404 si no
    existe, 403 si no está asignada). Admin/dev acceden a todas."""
    try:
        esp_id = int(area_id)
    except (TypeError, ValueError):
        raise HTTPException(422, detail="Área inválida.")
    esp = servicio_areas.obtener_area(esp_id)
    if not esp:
        raise HTTPException(404, detail="Área no encontrada.")
    if not _es_privilegiado(sesion) and esp_id not in (sesion.get("area_ids") or []):
        raise HTTPException(403, detail="No tienes acceso a esta área.")
    return esp


def _resolver_tabla_pacientes(sesion: dict, ambiente: str,
                              area_id: int | None) -> tuple[str, dict | None]:
    """Tabla de pacientes a usar: la de la area (autorizada) o la
    legacy del entorno. Devuelve (tabla, area|None)."""
    if area_id is None:
        _exigir_base_desarrollo(sesion, entorno_valido(ambiente))
        return tabla_pacientes(ambiente), None
    esp = _exigir_area(sesion, area_id)
    tabla = esp["nombre_tabla_base"]
    if not servicio_areas.tabla_valida(tabla):
        raise HTTPException(500, detail="La tabla registrada del área no es válida.")
    return tabla, esp


def _exigir_base_desarrollo(sesion: dict, ambiente: str, area_id: int | None = None) -> None:
    if area_id is None and ambiente == "desarrollo" and not _es_privilegiado(sesion):
        raise HTTPException(403, detail="La base de desarrollo es exclusiva de administradores y desarrolladores.")


def _iniciales_paciente(nombre: str | None) -> str:
    letras = [next((c for c in parte if c.isalpha()), "")
              for parte in (nombre or "").split()]
    return " ".join(f"{c.upper()}." for c in letras if c) or "—"


def _telefono_paciente_oculto(numero: str | None) -> str:
    digitos = re.sub(r"\D", "", numero or "")
    if re.fullmatch(r"(?:569\d{8}|56\d{8}|9\d{7,8})", digitos):
        return f"+569 **** *{digitos[-3:]}"
    return "—"


def _ocultar_datos_paciente(fila: dict) -> None:
    fila["nombre"] = _iniciales_paciente(" ".join(
        x for x in (fila.get("nombre"), fila.get("apellido")) if x))
    fila["apellido"] = ""
    fila["telefono"] = _telefono_paciente_oculto(fila.get("telefono"))
    fila["ultimo_mensaje_recibido"] = None
    fila["ultimo_error"] = None
    fila["tratamiento_ultima_atencion"] = None
    fila["fecha_ultima_atencion"] = None


def _rechazados_visibles(rechazados: list[dict], tabla: str, sesion: dict) -> list[dict]:
    puede_ver_datos = tiene_permiso(sesion, "pacientes_ver_datos")
    salida = []
    for r in rechazados:
        visible = dict(r)
        if not puede_ver_datos:
            visible["nombre"] = _iniciales_paciente(r.get("nombre"))
            visible["telefono"] = _telefono_paciente_oculto(r.get("telefono"))
        salida.append(visible)
    return salida


def _cond_tabla_log(tabla: str | None) -> tuple[str, tuple]:
    """Fragmento SQL para aislar filas de log_envios por tabla de origen.

    Las filas legacy tienen `tabla_pacientes` NULL; las de area llevan
    su tabla. Así no se mezclan historiales entre tablas con IDs coincidentes.
    """
    if not tabla:
        return "AND tabla_pacientes IS NULL", ()
    if tabla in ("pacientes_dev", "pacientes_prod"):
        return "AND COALESCE(tabla_pacientes, '') IN ('', %s)", (tabla,)
    return "AND tabla_pacientes = %s", (tabla,)


def _cond_tabla_log_segura(tabla: str | None, ambiente: str) -> tuple[str, tuple]:
    """Igual que `_cond_tabla_log`, pero no filtra nada si la base aún no
    tiene la columna (migración pendiente): nunca rompe una base antigua."""
    if "tabla_pacientes" not in columnas_tabla("log_envios", ambiente):
        return "", ()
    return _cond_tabla_log(tabla)


def _validar_plantilla_area(sesion: dict, area_id: int | None) -> int | None:
    """Valida la asociación plantilla -> area (404/403). None = global.
    El usuario normal no puede usar plantillas globales: siempre debe asociar
    una de sus areas asignadas."""
    if area_id is None:
        if sesion.get("rol") == "usuario":
            raise HTTPException(
                422, detail="Debes asociar la plantilla a una de tus áreas asignadas.")
        return None
    return int(_exigir_area(sesion, area_id)["id"])


def _exigir_plantilla_en_alcance(sesion: dict, p: dict) -> None:
    """El usuario normal solo toca plantillas de sus areas asignadas.
    Excepción: sus propias pendientes/rechazadas previas (globales) sí las
    puede corregir o eliminar para asignarles area."""
    if sesion.get("rol") != "usuario":
        return
    if p.get("area_id") in set(sesion.get("area_ids") or []):
        return
    if _aprobacion_plantilla(p) != "aprobada" and _es_creador_plantilla(p, sesion):
        return
    raise HTTPException(403, detail="Solo puedes gestionar plantillas de tus áreas asignadas.")


def _areas_para_respuesta(sesion: dict) -> list[dict]:
    """Lista de areas para respuestas de sesión (login/me)."""
    if _es_privilegiado(sesion):
        return servicio_areas.listar_areas()
    uid = servicio_areas.usuario_id_por_correo(sesion.get("usuario", "") or "")
    if not uid:
        return []
    return servicio_areas.areas_de_usuario(uid)


def login(body: LoginIn):
    usuario = usuario_buscar(body.usuario)
    guardado = (usuario or {}).get("clave_hash") or ""
    if not verificar_clave(body.clave, guardado):
        raise HTTPException(401, detail="Usuario o contraseña incorrectos")
    if not usuario.get("activo", True):
        raise HTTPException(403, detail="Tu cuenta está desactivada. Contacta a un administrador.")
    _migrar_clave_legacy(usuario, body.clave, guardado)

    token = uuid.uuid4().hex
    ahora = time.time()
    SESIONES[token] = {
        "usuario": str(usuario.get("usuario", "")).strip().lower(),
        "rol": usuario.get("rol", "usuario"),
        "nombre": usuario.get("nombre", body.usuario),
        "permisos": permisos_efectivos(usuario),
        "creada": ahora,
        "actividad": ahora,
        "actividad_guardada": ahora,
    }
    guardar_sesiones()
    s = SESIONES[token]
    return {"token": token, "rol": s["rol"], "nombre": s["nombre"], "permisos": s["permisos"],
            "areas": _areas_para_respuesta(s)}


def auth_me(sesion: dict = Depends(sesion_actual)):
    """Rol y permisos vigentes de la sesión actual (para refrescar el cliente)."""
    return {
        "usuario": sesion.get("usuario"),
        "nombre": sesion.get("nombre"),
        "rol": sesion.get("rol"),
        "permisos": sesion.get("permisos") or [],
        "areas": _areas_para_respuesta(sesion),
        "correo_recuperacion": sesion.get("correo_recuperacion", ""),
    }


def cambiar_clave_propia(body: ClavePropiaIn, sesion: dict = Depends(sesion_actual)):
    """Cualquier cuenta puede cambiar su propia contraseña indicando la actual.
    Si la cuenta tiene un correo de recuperación guardado, se le avisa ahí."""
    correo = str(sesion.get("usuario", "")).strip().lower()
    u = usuario_buscar(correo)
    if u is None:
        raise HTTPException(401, detail="Tu cuenta ya no está disponible. Inicia sesión de nuevo.")
    if not verificar_clave(body.clave_actual, u.get("clave_hash") or ""):
        raise HTTPException(403, detail="La contraseña actual no es correcta.")
    err = validar_clave_segura(body.clave_nueva)
    if err:
        raise HTTPException(422, detail=err)
    usuario_cambiar_clave(correo, hash_clave(body.clave_nueva))
    destino = (u.get("correo_recuperacion") or "").strip()
    if destino:
        _enviar_correo(
            destino, "[SNW] Tu contraseña cambió",
            _html_correo_clave_cambiada(u.get("nombre", "") or correo),
        )
    return {"ok": True}


def cambiar_correo_recuperacion(body: CorreoRecuperacionIn, sesion: dict = Depends(sesion_actual)):
    """La cuenta define a qué correo llegará el enlace de «Olvidé mi contraseña».
    Para las cuentas cuyo usuario ya es un correo suele ser el mismo; admin/dev
    (que entran con un nombre corto) lo necesitan para poder recuperar el acceso."""
    yo = str(sesion.get("usuario", "")).strip().lower()
    correo_rec = (body.correo or "").strip().lower()
    if not _EMAIL_RE.match(correo_rec):
        raise HTTPException(422, detail="Escribe un correo electrónico válido.")
    if correo_en_uso(correo_rec, excluir_usuario=yo):
        raise HTTPException(409, detail="Ese correo ya está en uso en otra cuenta.")
    usuario_set_correo_recuperacion(yo, correo_rec)
    return {"ok": True, "correo_recuperacion": correo_rec}


def _html_correo_clave_cambiada(nombre: str) -> str:
    n = _html.escape(nombre or "")
    return f"""
    <html><body style="font-family: Arial, sans-serif; color: #24303c;">
      <h2>Tu contraseña cambió</h2>
      <p>Hola {n}, te avisamos que la contraseña de tu cuenta de SNW se acaba de cambiar
      desde «Mi cuenta».</p>
      <p style="font-size:13px; color:#66757f;">Si fuiste tú, no necesitas hacer nada. Si no
      reconoces este cambio, contacta a un administrador de inmediato.</p>
    </body></html>
    """


def _html_correo_invitacion(enlace: str) -> str:
    return f"""
    <html><body style="font-family: Arial, sans-serif; color: #24303c;">
      <h2>Te invitaron a SNW</h2>
      <p>Un administrador te invitó a crear una cuenta en el Sistema de Notificaciones WhatsApp.</p>
      <p style="margin:24px 0;">
        <a href="{enlace}" style="display:inline-block; background:#128c7e; color:#fff; padding:12px 22px; border-radius:8px; text-decoration:none; font-weight:bold;">Crear mi cuenta</a>
      </p>
      <p style="font-size:13px; color:#66757f;">El enlace dura <strong>48 horas</strong>. Si no esperabas esta invitación, ignora este correo.</p>
      <p style="font-size:12px; color:#66757f;">Si el botón no funciona, copia y pega este enlace:<br>{enlace}</p>
    </body></html>
    """


def _html_correo_reset(nombre: str, enlace: str) -> str:
    n = _html.escape(nombre or "")
    return f"""
    <html><body style="font-family: Arial, sans-serif; color: #24303c;">
      <h2>Restablecer tu contraseña</h2>
      <p>Hola {n}, recibimos una solicitud para restablecer la contraseña de tu cuenta de SNW.</p>
      <p style="margin:24px 0;">
        <a href="{enlace}" style="display:inline-block; background:#128c7e; color:#fff; padding:12px 22px; border-radius:8px; text-decoration:none; font-weight:bold;">Crear una contraseña nueva</a>
      </p>
      <p style="font-size:13px; color:#66757f;">El enlace dura <strong>2 horas</strong>. Si no fuiste tú, ignora este correo: tu contraseña no cambia.</p>
      <p style="font-size:12px; color:#66757f;">Si el botón no funciona, copia y pega este enlace:<br>{enlace}</p>
    </body></html>
    """


def olvide_clave(body: OlvideIn):
    """Pide un enlace de restablecimiento. Responde siempre igual (no revela si
    la cuenta existe). El enlace llega al correo de recuperación de la cuenta."""
    correo = (body.correo or "").strip().lower()
    if _EMAIL_RE.match(correo):
        cuenta = usuario_por_recuperacion(correo)
        if cuenta:
            destino = cuenta.get("correo_recuperacion") or ""
            if not destino and _EMAIL_RE.match(str(cuenta.get("usuario", ""))):
                destino = cuenta["usuario"]
            if _EMAIL_RE.match(destino):
                token = secrets.token_hex(32)
                reset_crear(token, cuenta["usuario"], horas=2)
                enlace = f"{url_base()}/reset.html?token={token}"
                _enviar_correo(destino, "[SNW] Restablecer tu contraseña",
                               _html_correo_reset(cuenta.get("nombre") or cuenta["usuario"], enlace))
    return {"ok": True}


def reset_verificar(token: str):
    est = reset_estado(token)
    if est.get("estado") == "ok":
        return {"ok": True}
    detalle = {
        "usado": "Este enlace ya se usó. Solicita uno nuevo desde «Olvidé mi contraseña».",
        "expirado": "El enlace expiró (dura 2 horas). Solicita uno nuevo.",
    }.get(est.get("estado"), "El enlace no es válido.")
    raise HTTPException(400, detail=detalle)


def reset_aplicar(body: ResetIn):
    est = reset_estado(body.token)
    if est.get("estado") != "ok":
        raise HTTPException(400, detail="El enlace no es válido o expiró. Solicita uno nuevo.")
    err = validar_clave_segura(body.clave_nueva)
    if err:
        raise HTTPException(422, detail=err)
    correo = str(est["usuario"]).strip().lower()
    usuario_cambiar_clave(correo, hash_clave(body.clave_nueva))
    reset_consumir(body.token)
    for tk, s in list(SESIONES.items()):
        if str(s.get("usuario", "")).strip().lower() == correo:
            SESIONES.pop(tk, None)
    guardar_sesiones()
    return {"ok": True}


def logout(request: Request):
    authz = request.headers.get("Authorization", "")
    token = authz[7:] if authz.startswith("Bearer ") else ""
    SESIONES.pop(token, None)
    guardar_sesiones()
    return {"ok": True}


def invitar_usuario(body: InvitarIn, sesion: dict = Depends(solo_admin)):
    """Un admin/dev invita a crear una cuenta: se le manda un correo con un
    enlace (48 h) para que la persona elija su propia contraseña. La cuenta
    nace con rol `usuario` y los permisos básicos recién al activarse."""
    correo = (body.correo or "").strip().lower()
    if not _EMAIL_RE.match(correo):
        raise HTTPException(422, detail="Escribe un correo electrónico válido.")
    if usuario_buscar(correo) is not None:
        raise HTTPException(409, detail="Ya existe una cuenta con ese correo.")
    token = secrets.token_hex(32)
    invite_crear(token, correo, invitado_por=sesion.get("usuario", ""), horas=48)
    enlace = f"{url_base()}/registro.html?token={token}"
    enviado = _enviar_correo(correo, "[SNW] Crea tu cuenta",
                              _html_correo_invitacion(enlace))
    auditoria_registrar(sesion.get("usuario", ""), "invitar", correo,
                        "Invitación enviada" if enviado else "Invitación creada (no se pudo enviar el correo)")
    return {"ok": True, "correo_enviado": enviado}


def invitacion_verificar(token: str):
    est = invite_estado(token)
    if est.get("estado") == "ok":
        return {"ok": True, "correo": est["correo"]}
    detalle = {
        "usado": "Este enlace ya se usó.",
        "expirado": "El enlace expiró (dura 48 horas). Pide que te inviten de nuevo.",
    }.get(est.get("estado"), "El enlace no es válido.")
    raise HTTPException(400, detail=detalle)


def activar_cuenta(body: ActivarCuentaIn):
    """Último paso de la invitación: la persona invitada elige su contraseña,
    la cuenta se crea con rol `usuario` y permisos básicos, y queda con la
    sesión ya iniciada (mismo formato de respuesta que /api/auth/login)."""
    est = invite_estado(body.token)
    if est.get("estado") != "ok":
        raise HTTPException(400, detail="El enlace no es válido o expiró. Pide que te inviten de nuevo.")
    err = validar_clave_segura(body.clave)
    if err:
        raise HTTPException(422, detail=err)
    correo = str(est["correo"]).strip().lower()
    if usuario_buscar(correo) is not None:
        invite_consumir(body.token)
        raise HTTPException(409, detail="Ya existe una cuenta con ese correo.")
    usuario_crear(
        correo, correo.split("@")[0], "usuario", list(PERMISOS_BASICOS),
        hash_clave(body.clave),
    )
    invite_consumir(body.token)
    invitador = est.get("invitado_por") or "invitación"
    # La actividad se registra EN la cuenta creada (actor = ella misma), no en
    # la que invitó: así aparece en «Actividad» de la cuenta nueva.
    auditoria_registrar(correo, "cuenta_creada", correo,
                        f"Cuenta creada por invitación de {invitador}" if est.get("invitado_por") else "Cuenta creada por invitación")

    usuario = usuario_buscar(correo)
    token = uuid.uuid4().hex
    ahora = time.time()
    SESIONES[token] = {
        "usuario": correo,
        "rol": usuario.get("rol", "usuario"),
        "nombre": usuario.get("nombre", correo),
        "permisos": permisos_efectivos(usuario),
        "creada": ahora,
        "actividad": ahora,
        "actividad_guardada": ahora,
    }
    guardar_sesiones()
    s = SESIONES[token]
    return {"token": token, "rol": s["rol"], "nombre": s["nombre"], "permisos": s["permisos"],
            "areas": _areas_para_respuesta(s)}


def _puede_gestionar(actor: dict, objetivo: dict) -> tuple[bool, str]:
    """Reglas de quién puede tocar la cuenta `objetivo`."""
    if str(objetivo.get("usuario", "")).strip().lower() == str(actor.get("usuario", "")).strip().lower():
        return False, "No puedes modificar tu propia cuenta."
    if actor.get("rol") == "administrador" and objetivo.get("rol") in ROLES_PRIVILEGIADOS:
        return False, "Un administrador solo puede gestionar cuentas de rol «usuario»."
    return True, ""


def listar_usuarios(sesion: dict = Depends(solo_admin)):
    yo = str(sesion.get("usuario", "")).strip().lower()
    esp_por_usuario = servicio_areas.areas_por_usuarios()
    filas = []
    for u in usuarios_listar():
        rol = u.get("rol", "usuario")
        es_actual = str(u.get("usuario", "")).strip().lower() == yo
        puede, motivo = _puede_gestionar(sesion, u)
        filas.append({
            "usuario": u.get("usuario"),
            "nombre": u.get("nombre") or "",
            "rol": rol,
            "permisos": permisos_efectivos(u),
            "areas": esp_por_usuario.get(u.get("usuario"), []),
            "rol_total": rol in ROLES_PRIVILEGIADOS,
            "es_actual": es_actual,
            "editable": puede,
            "motivo_bloqueo": motivo,
            "activo": u.get("activo", True),
            "correo_recuperacion": u.get("correo_recuperacion") or "",
        })
    return {
        "usuarios": filas,
        "permisos_validos": list(PERMISOS_VALIDOS),
        "roles": list(ROLES),
        "mi_rol": sesion.get("rol"),
        "puede_cambiar_rol": sesion.get("rol") in ROLES_PRIVILEGIADOS,
        "desarrolladores": contar_desarrolladores(),
        "max_desarrolladores": MAX_DESARROLLADORES,
    }


def actualizar_usuario(usuario: str, body: UsuarioUpdIn, sesion: dict = Depends(solo_admin)):
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)

    nuevo_rol = None
    if body.rol is not None and body.rol != obj.get("rol"):
        if sesion.get("rol") == "desarrollador":
            if body.rol not in ROLES:
                raise HTTPException(422, detail="Rol no válido.")
        elif sesion.get("rol") == "administrador":
            # Un administrador gestiona cuentas de rol «usuario» y
            # «supervisor» (nunca «desarrollador», ni las puede crear).
            if body.rol not in ("usuario", "supervisor", "administrador"):
                raise HTTPException(403, detail="Un administrador solo puede dar permisos de usuario, supervisor o administrador.")
        else:
            raise HTTPException(403, detail="No puedes cambiar el rol de esta cuenta.")
        if body.rol == "desarrollador" and contar_desarrolladores(excluir=obj["usuario"]) >= MAX_DESARROLLADORES:
            raise HTTPException(409, detail=f"Solo puede haber {MAX_DESARROLLADORES} desarrolladores.")
        nuevo_rol = body.rol

    nuevo_nombre = None
    if body.nombre is not None:
        nuevo_nombre = body.nombre.strip()[:120] or obj.get("nombre") or obj["usuario"].split("@")[0]

    nuevos_permisos = None
    if body.permisos is not None:
        nuevos_permisos = [p for p in body.permisos if p in PERMISOS_VALIDOS]
        for tipo in ("envio_manual", "envio_programado"):
            if tipo not in nuevos_permisos and f"{tipo}_directo" in nuevos_permisos:
                nuevos_permisos.remove(f"{tipo}_directo")
        # "Administrar tarifas y costos" necesita "Estadísticas".
        if "tarifas_editar" in nuevos_permisos and "estadisticas" not in nuevos_permisos:
            nuevos_permisos.append("estadisticas")

    # Arma el detalle de auditoría ANTES de aplicar los cambios (compara contra
    # el estado que tenía la cuenta) para que quede trazable qué cambió y quién.
    cambios = []
    if nuevo_rol is not None:
        cambios.append(f"Rol: {obj.get('rol')} → {nuevo_rol}")
    if nuevos_permisos is not None:
        antes = set(obj.get("permisos") or [])
        despues = set(nuevos_permisos)
        agregados = sorted(despues - antes)
        quitados = sorted(antes - despues)
        if agregados or quitados:
            partes = []
            if agregados:
                partes.append("+" + ", +".join(agregados))
            if quitados:
                partes.append("-" + ", -".join(quitados))
            cambios.append("Permisos: " + "; ".join(partes))
    if body.activo is not None and bool(body.activo) != bool(obj.get("activo", True)):
        cambios.append("Cuenta reactivada" if body.activo else "Cuenta desactivada")

    usuario_actualizar(obj["usuario"], nombre=nuevo_nombre, rol=nuevo_rol, permisos=nuevos_permisos,
                        activo=body.activo)
    if cambios:
        auditoria_registrar(sesion.get("usuario", ""), "editar", obj["usuario"], "; ".join(cambios))
    if body.activo is False:
        # Corta el acceso al instante: cierra cualquier sesión abierta de esa cuenta.
        for tk, s in list(SESIONES.items()):
            if str(s.get("usuario", "")).strip().lower() == obj["usuario"]:
                SESIONES.pop(tk, None)
        guardar_sesiones()
    fresco = usuario_buscar(obj["usuario"]) or obj
    return {"ok": True, "usuario": fresco["usuario"], "rol": fresco["rol"],
            "permisos": permisos_efectivos(fresco), "activo": fresco.get("activo", True)}


def asignar_correo_recuperacion(usuario: str, body: CorreoRecuperacionIn, sesion: dict = Depends(solo_admin)):
    """Un admin/dev le asigna (o cambia) el correo de recuperación a una cuenta
    que gestiona, típicamente para poder mandarle luego un enlace de cambio de
    contraseña. Se verifica que ese correo no esté ya en uso en otra cuenta."""
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)
    correo_rec = (body.correo or "").strip().lower()
    if not _EMAIL_RE.match(correo_rec):
        raise HTTPException(422, detail="Escribe un correo electrónico válido.")
    if correo_en_uso(correo_rec, excluir_usuario=obj["usuario"]):
        raise HTTPException(409, detail="Ese correo ya está en uso en otra cuenta.")
    usuario_set_correo_recuperacion(obj["usuario"], correo_rec)
    auditoria_registrar(sesion.get("usuario", ""), "correo_recuperacion", obj["usuario"],
                        f"Correo de recuperación asignado: {correo_rec}")
    return {"ok": True, "correo_recuperacion": correo_rec}


def enviar_cambio_clave(usuario: str, sesion: dict = Depends(solo_admin)):
    """Un admin/dev activa el cambio de contraseña de una cuenta que gestiona:
    le manda el mismo enlace de «Olvidé mi contraseña» al correo que la cuenta
    tiene registrado. Requiere que ya haya un correo (propio o de recuperación)."""
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)
    destino = (obj.get("correo_recuperacion") or "").strip()
    if not destino and _EMAIL_RE.match(str(obj.get("usuario", ""))):
        destino = obj["usuario"]
    if not _EMAIL_RE.match(destino):
        raise HTTPException(400, detail="Esta cuenta no tiene un correo asignado. Asígnale uno primero.")
    token = secrets.token_hex(32)
    reset_crear(token, obj["usuario"], horas=2)
    enlace = f"{url_base()}/reset.html?token={token}"
    enviado = _enviar_correo(destino, "[SNW] Restablecer tu contraseña",
                              _html_correo_reset(obj.get("nombre") or obj["usuario"], enlace))
    auditoria_registrar(sesion.get("usuario", ""), "reset_clave", obj["usuario"],
                        f"Enlace de cambio de contraseña enviado a {destino}")
    return {"ok": True, "correo_enviado": enviado, "destino": destino}


def envios_de_usuario(usuario: str, sesion: dict = Depends(solo_admin)):
    """Auditoría de lotes manuales y programados de una cuenta, sin duplicados."""
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    com_col = "e.comentario" if "comentario" in columnas_tabla("envios", "produccion") else "NULL AS comentario"
    sql = (f"SELECT e.id, e.base_datos, e.plantilla_clave, e.plantilla_nombre, e.total_pacientes,"
           f" e.enviados, e.fallidos, e.invalidos, e.estado, e.programado_id,"
           f" {com_col}, e.fecha_hora, p.creado AS programado_creado"
           " FROM envios e LEFT JOIN envios_programados p ON p.id = e.programado_id"
           " WHERE e.usuario = %s ORDER BY e.id DESC LIMIT 200")
    with conectar("produccion") as conn, conn.cursor() as cur:
        cur.execute(sql, (obj["usuario"],))
        filas = list(cur.fetchall())
        # Los programados ejecutados ya tienen un lote en `envios`. Para datos
        # anteriores a programado_id se omiten los "enviado" sin vínculo:
        # no existe forma fiable de asociarles el lote histórico.
        cur.execute(
            "SELECT p.id, p.tabla AS base_datos, p.plantilla_nombre, p.limite AS total_pacientes,"
            " p.estado, p.creado AS fecha_hora, p.motivo AS comentario"
            " FROM envios_programados p"
            " WHERE p.creador = %s AND (p.estado <> 'enviado' OR p.job_id IS NULL)"
            " AND NOT EXISTS (SELECT 1 FROM envios e WHERE e.programado_id = p.id)"
            " ORDER BY p.id DESC LIMIT 200",
            (obj["usuario"],),
        )
        programados = list(cur.fetchall())
    for f in filas:
        f["origen"] = "programado" if f.pop("programado_id", None) is not None else "manual"
        fecha_lote = f.pop("fecha_hora")
        f["_orden"] = f.pop("programado_creado") or fecha_lote
        f["fecha"] = f["_orden"].strftime("%d-%m-%Y %H:%M")
        f["costo"] = _costo_estimado_por_clave(f.get("plantilla_clave") or "", f.get("total_pacientes") or 0)
    for f in programados:
        f["id"] = f"prog-{f['id']}"
        f["origen"] = "programado"
        f["plantilla_clave"] = ""
        f["_orden"] = f.pop("fecha_hora")
        f["fecha"] = f["_orden"].strftime("%d-%m-%Y %H:%M") if f["_orden"] else "—"
        f["costo"] = None
        filas.append(f)
    filas.sort(key=lambda f: f["_orden"] or datetime.datetime.min, reverse=True)
    for f in filas:
        f.pop("_orden", None)
    return filas[:200]


def auditoria_de_usuario(usuario: str, sesion: dict = Depends(solo_admin)):
    """Trazabilidad de la cuenta: qué hizo (a quién invitó, a quién le cambió
    permisos/rol/acceso, a quién le asignó un correo de recuperación o le
    activó el cambio de contraseña, qué plantilla creó, etc.). Se guarda en
    la cuenta que HIZO la acción, no en la que la recibió. De solo lectura,
    igual que «Envíos realizados»: no aplican las reglas de «quién gestiona a
    quién»."""
    obj = usuario_buscar(usuario)
    correo = (usuario or "").strip().lower()
    if obj is None and not auditoria_listar(correo, limite=1, campo="actor"):
        raise HTTPException(404, detail="Usuario no encontrado.")
    filas = auditoria_listar(correo, campo="actor")
    for f in filas:
        f["fecha"] = f.pop("fecha_hora").strftime("%d-%m-%Y %H:%M")
    return filas


def eliminar_usuario(usuario: str, sesion: dict = Depends(solo_admin)):
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)
    correo = str(obj.get("usuario", "")).strip().lower()
    usuario_borrar(correo)
    auditoria_registrar(sesion.get("usuario", ""), "eliminar", correo, "Cuenta eliminada")
    for tk, s in list(SESIONES.items()):
        if str(s.get("usuario", "")).strip().lower() == correo:
            SESIONES.pop(tk, None)
    guardar_sesiones()
    return {"ok": True}


# ===========================================================================
#  Areaes y roles dinámicos (Fase 1 multi-area)
# ===========================================================================

# Cada área vive en UNA sola tabla `pacientes_<slug>` (sin sufijo de
# entorno). El rol global de `usuarios` no se toca: el acceso por área
# va en `roles_area` / `usuario_area_roles`.

_ERRORES_ESPECIALIDAD = {
    "nombre_vacio": (422, "Escribe el nombre del área."),
    "nombre_largo": (422, "El nombre no puede superar los 150 caracteres."),
    "slug_vacio": (422, "El nombre no genera un identificador técnico válido."),
    "slug_invalido": (422, "El nombre no genera un identificador técnico válido."),
    "modo_invalido": (422, "Modo inválido. Usa: preguntar, reutilizar o nueva."),
    "no_existe": (404, "Area no encontrada."),
    "nombre_duplicado": (409, "Ya existe otra área con ese nombre visible."),
    "tabla_larga": (409, "El nombre genera una tabla demasiado larga."),
    "tabla_invalida": (500, "La tabla registrada de la area no es válida."),
    "sin_sufijo_libre": (409, "No se encontró un sufijo numérico libre para la tabla."),
    "codificacion": (422, "El archivo debe estar en UTF-8 o Windows-1252."),
    "csv_vacio": (422, "El archivo CSV está vacío."),
    "mapeo_invalido": (422, "La asignación de columnas del CSV no es válida."),
    "mapeo_columna": (422, "El CSV tiene encabezados vacíos, repetidos o una columna asignada no existe."),
    "mapeo_duplicado": (422, "Cada columna del CSV solo puede asignarse a un campo."),
}


def _error_area(codigo: str) -> HTTPException:
    if codigo.startswith("columnas:"):
        faltan = codigo.split(":", 1)[1]
        return HTTPException(422, detail=f"Faltan columnas obligatorias en el CSV: {faltan}.")
    estado, detalle = _ERRORES_ESPECIALIDAD.get(codigo, (500, "Error en la area."))
    return HTTPException(estado, detail=detalle)


def listar_areas(sesion: dict = Depends(solo_admin)):
    """Todas las areas con su tabla y rol (solo admin/dev)."""
    return reservo_bases.presentar_areas(servicio_areas.listar_areas())


def mis_areas(sesion: dict = Depends(sesion_actual)):
    """Areaes visibles para la sesión: todas si es privilegiada, solo
    las asignadas en caso contrario."""
    if sesion.get("rol") in ROLES_PRIVILEGIADOS:
        return reservo_bases.presentar_areas(servicio_areas.listar_areas())
    uid = servicio_areas.usuario_id_por_correo(sesion.get("usuario", ""))
    if not uid:
        return []
    return reservo_bases.presentar_areas(servicio_areas.areas_de_usuario(uid))


def crear_area(body: AreaIn, sesion: dict = Depends(solo_admin)):
    """Crea una area con su tabla `pacientes_<slug>` y su rol.

    Si el nombre visible ya existe y no se indicó `modo`, no crea nada y
    responde 409 con las coincidencias para que la UI pregunte
    «utilizar existente / crear nueva».
    """
    try:
        prep = servicio_areas.preparar_area(body.nombre, body.modo)
    except ValueError as e:
        raise _error_area(str(e))
    if prep["decision"] == "preguntar":
        raise HTTPException(409, detail={
            "mensaje": "Ya existe un área con este nombre. ¿Qué deseas hacer?",
            "existentes": prep["existentes"],
        })
    if prep["decision"] == "reutilizar":
        esp = prep["area"]
        auditoria_registrar(sesion.get("usuario", ""), "area_reutilizar",
                            esp["nombre_visible"], f"Tabla {esp['nombre_tabla_base']}")
        return {"reutilizada": True, "area": esp}
    try:
        esp = servicio_areas.crear_area(prep["nombre"], prep["slug"])
    except ValueError as e:
        raise _error_area(str(e))
    auditoria_registrar(sesion.get("usuario", ""), "area_crear",
                        esp["nombre_visible"], f"Tabla {esp['nombre_tabla_base']}")
    return {"creada": True, "area": esp}


def renombrar_area(area_id: int, body: AreaRenombrarIn,
                           sesion: dict = Depends(solo_admin)):
    """Cambia el nombre visible (y el del rol). La tabla física NO cambia."""
    try:
        esp = servicio_areas.renombrar_area(area_id, body.nombre_visible)
    except ValueError as e:
        raise _error_area(str(e))
    auditoria_registrar(sesion.get("usuario", ""), "area_renombrar",
                        esp.get("nombre_visible", ""), f"Tabla {esp.get('nombre_tabla_base', '')}")
    return {"ok": True, "area": esp}


def asignar_rol_area(area_id: int, body: RolAreaIn,
                             sesion: dict = Depends(solo_admin)):
    """Da a una cuenta el rol de la area (acceso a su tabla)."""
    obj = usuario_buscar(body.usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)
    uid = servicio_areas.usuario_id_por_correo(obj["usuario"])
    if not uid:
        raise HTTPException(404, detail="Usuario no encontrado.")
    try:
        rol = servicio_areas.asignar_rol_area(area_id, uid)
    except ValueError as e:
        raise _error_area(str(e))
    if rol["asignado"]:
        auditoria_registrar(sesion.get("usuario", ""), "area_rol_asignar",
                            obj["usuario"], f"Rol «{rol['rol']}» asignado")
    return {"ok": True, **rol}


def retirar_rol_area(area_id: int, usuario: str,
                             sesion: dict = Depends(solo_admin)):
    """Quita a una cuenta el rol de la area."""
    obj = usuario_buscar(usuario)
    if obj is None:
        raise HTTPException(404, detail="Usuario no encontrado.")
    puede, motivo = _puede_gestionar(sesion, obj)
    if not puede:
        raise HTTPException(403, detail=motivo)
    uid = servicio_areas.usuario_id_por_correo(obj["usuario"])
    if not uid:
        raise HTTPException(404, detail="Usuario no encontrado.")
    retirado = servicio_areas.retirar_rol_area(area_id, uid)
    if retirado:
        auditoria_registrar(sesion.get("usuario", ""), "area_rol_retirar",
                            obj["usuario"], f"Rol de area {area_id} retirado")
    return {"ok": True, "retirado": retirado}


def eliminar_paciente_area(area_id: int, paciente_id: int,
                                   sesion: dict = Depends(solo_admin)):
    """Borra UN registro de la tabla de la area (solo admin/dev)."""
    try:
        borrado = servicio_areas.eliminar_paciente_area(area_id, paciente_id)
    except ValueError as e:
        raise _error_area(str(e))
    if not borrado:
        raise HTTPException(404, detail="Paciente no encontrado en esta área.")
    auditoria_registrar(sesion.get("usuario", ""), "area_paciente_eliminar",
                        f"area {area_id}", f"Paciente {paciente_id} eliminado")
    return {"ok": True}


def eliminar_tabla_area(area_id: int, sesion: dict = Depends(solo_admin)):
    """Elimina la area entera: tabla, rol, asignaciones y registro
    (solo admin/dev). El historial de envíos se conserva."""
    try:
        info = servicio_areas.eliminar_tabla_area(area_id)
    except ValueError as e:
        raise _error_area(str(e))
    auditoria_registrar(sesion.get("usuario", ""), "area_eliminar",
                        info["nombre_visible"], f"Tabla {info['nombre_tabla_base']} eliminada")
    return {"ok": True, **info}


def vaciar_tabla_area(area_id: int, sesion: dict = Depends(sesion_actual)):
    """Vacía SOLO los pacientes de la tabla de la area (los datos que se
    cargaron). Requiere permiso específico además de acceso al área.
    No toca la tabla física, el rol, las
    asignaciones ni el registro de la area; el historial de envíos de conserva."""
    privilegiado = _es_privilegiado(sesion)
    if not tiene_permiso(sesion, "pacientes_vaciar"):
        raise HTTPException(403, detail="No tienes permiso para vaciar pacientes.")
    esp = servicio_areas.obtener_area(area_id)
    if not esp:
        raise HTTPException(404, detail="Área no encontrada.")
    uid = servicio_areas.usuario_id_por_correo(sesion.get("usuario", ""))
    if not servicio_areas.puede_acceder_area(privilegiado, uid, area_id):
        raise HTTPException(403, detail="No tienes acceso a esta área.")
    try:
        info = servicio_areas.vaciar_tabla_area(area_id)
    except ValueError as e:
        raise _error_area(str(e))
    auditoria_registrar(sesion.get("usuario", ""), "area_vaciar", esp["nombre_visible"],
                        f"{info['pacientes_eliminados']} pacientes vaciados de {info['nombre_tabla_base']}")
    return {"ok": True, **info}


async def importar_pacientes_csv(area_id: int, archivo: UploadFile = File(...),
                                 mapeo_csv: str | None = Form(None),
                                 fila_inicial: int = Query(2, ge=2),
                                 sesion: dict = Depends(sesion_actual)):
    """Carga pacientes vía CSV en la tabla de la area.

    Admin/dev (acceso global) o cuentas con permiso de subir CSV Y el rol de
    la area asignado.
    """
    esp = servicio_areas.obtener_area(area_id)
    if not esp:
        raise HTTPException(404, detail="Área no encontrada.")
    privilegiado = _es_privilegiado(sesion)
    if not privilegiado and not tiene_permiso(sesion, "csv_subir"):
        raise HTTPException(403, detail="No tienes permiso para cargar pacientes.")
    uid = servicio_areas.usuario_id_por_correo(sesion.get("usuario", ""))
    if not servicio_areas.puede_acceder_area(privilegiado, uid, area_id):
        raise HTTPException(403, detail="No tienes acceso a esta área.")
    if uid is None:
        raise HTTPException(403, detail="No se pudo identificar la cuenta que sube el CSV.")
    # Nunca leer una petición arbitrariamente grande completa en memoria.
    datos = await archivo.read(CSV_MAX_BYTES + 1)
    if len(datos) > CSV_MAX_BYTES:
        raise HTTPException(413, detail="El archivo supera los 5 MB.")
    mapeo = None
    if isinstance(mapeo_csv, str):
        if len(mapeo_csv) > 4096:
            raise _error_area("mapeo_invalido")
        try:
            mapeo = json.loads(mapeo_csv)
        except ValueError:
            raise _error_area("mapeo_invalido") from None
        if not isinstance(mapeo, dict):
            raise _error_area("mapeo_invalido")
    try:
        opciones = {"fila_inicial": fila_inicial}
        if mapeo is not None:
            opciones["mapeo"] = mapeo
        informe = await asyncio.to_thread(servicio_areas.importar_pacientes_csv,
                                          area_id, datos, uid, **opciones)
    except ValueError as e:
        raise _error_area(str(e))
    auditoria_registrar(sesion.get("usuario", ""), "area_csv",
                        esp["nombre_visible"],
                        f"{informe['insertados']} insertados, {informe.get('actualizados', 0)} "
                        f"actualizados y {informe.get('propagados', 0)} propagados de "
                        f"{informe['procesados']} procesados; "
                        f"{informe.get('omitidos_eliminados', 0)} omitidos por eliminación")
    return {"ok": True, "area": esp, "informe": informe}


# Plantillas de muestra de Meta (ej. hello_world): viven allá y no se pueden
# editar ni eliminar desde acá (Meta tampoco deja borrarlas).
def _es_plantilla_protegida(p: dict) -> bool:
    return (p.get("clave") or "") == "hello_world" or (p.get("whatsapp_template") or "") == "hello_world"


def _plantilla_valida(p) -> bool:
    """Descarta entradas rotas (ej. ediciones manuales de plantillas.json que
    dejan un objeto a medias): hace falta id, nombre y texto como mínimo."""
    return (
        isinstance(p, dict)
        and p.get("id") is not None
        and bool(str(p.get("nombre") or "").strip())
        and bool(str(p.get("texto") or "").strip())
    )


# --- Nombres eliminados (política de Meta: 30 días) ---------------------------
# Meta no permite crear un template con el nombre de uno eliminado hasta
# pasados 30 días. Se guarda cada eliminación con su fecha; al crear se
# rechaza el nombre (o clave/template equivalente) si está en cuarentena.
DATA_ELIMINADAS = BASE_DIR / "data" / "plantillas_eliminadas.json"
REUSO_ELIMINADA_MS = 30 * 24 * 3600 * 1000


def _eliminadas_vigentes() -> list:
    """Entradas con menos de 30 días (las más viejas ya liberan el nombre)."""
    try:
        datos = json.loads(DATA_ELIMINADAS.read_text(encoding="utf-8"))
        lista = datos if isinstance(datos, list) else []
    except FileNotFoundError:
        return []
    except Exception as e:
        log_error(f"_eliminadas_vigentes: {DATA_ELIMINADAS.name} ilegible", e)
        return []
    ahora = int(time.time() * 1000)
    return [e for e in lista
            if isinstance(e, dict) and ahora - int(e.get("eliminada_en") or 0) < REUSO_ELIMINADA_MS]


def _registrar_eliminada(nombre: str, clave: str, whatsapp_template: str | None) -> None:
    """Guarda el nombre en cuarentena (solo si llegó a existir en Meta)."""
    if not (whatsapp_template or "").strip():
        return
    try:
        vigentes = _eliminadas_vigentes()
        vigentes.append({
            "nombre": (nombre or "").strip(),
            "clave": (clave or "").strip(),
            "whatsapp_template": (whatsapp_template or "").strip(),
            "eliminada_en": int(time.time() * 1000),
        })
        DATA_ELIMINADAS.write_text(json.dumps(vigentes, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    except Exception as e:
        log_error("_registrar_eliminada", e)


def _validar_nombre_reusable(nombre: str, clave: str, whatsapp_template: str | None) -> None:
    """409 si el nombre/clave/template se eliminó hace menos de 30 días."""
    nom = (nombre or "").strip().lower()
    wt = (whatsapp_template or "").strip()
    for e in _eliminadas_vigentes():
        if ((e.get("nombre") or "").strip().lower() == nom
                or (e.get("clave") or "") == (clave or "")
                or ((e.get("whatsapp_template") or "") and (e.get("whatsapp_template") or "") == wt)):
            restantes = REUSO_ELIMINADA_MS - (int(time.time() * 1000) - int(e.get("eliminada_en") or 0))
            dias = max(1, -(-restantes // (24 * 3600 * 1000)))
            raise HTTPException(
                409,
                detail=f"Por políticas de Meta, no se puede crear una plantilla con el nombre "
                       f"de una eliminada hasta pasados 30 días (restan {dias} días).",
            )


def leer_plantillas() -> list:
    try:
        datos = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if not isinstance(datos, list):
            return []
        return [p for p in datos if _plantilla_valida(p)]
    except FileNotFoundError:
        return []
    except Exception as e:
        log_error(f"leer_plantillas: {DATA_FILE.name} ilegible", e)
        return []


def escribir_plantillas(datos: list) -> None:
    DATA_FILE.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _resguardar_plantillas_antes_limpieza() -> None:
    """Copia recuperable del JSON original; nunca continuar si falla."""
    respaldo = DATA_FILE.with_name(f"plantillas-{time.time_ns()}.bak")
    try:
        shutil.copy2(DATA_FILE, respaldo)
    except OSError as e:
        log_error("_resguardar_plantillas_antes_limpieza", e)
        raise HTTPException(500, detail="No se pudo crear el respaldo de plantillas; no se eliminó ninguna.")




def slug(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.strip().lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return t[:40] or "plantilla"


def from_pacientes(ambiente: str, tabla: str | None = None, *, incluir_reservas: bool = True) -> str:
    """Cláusula FROM + LEFT JOIN sobre la tabla de pacientes del entorno
    (o la tabla explícita de una area)."""
    t = tabla or tabla_pacientes(ambiente)
    filtro_log = _filtro_log_paciente(t, ambiente, "l2")
    return (
        f" FROM {t} p"
        " LEFT JOIN log_envios l ON l.id = ("
        "   SELECT l2.id FROM log_envios l2"
        f"   WHERE l2.paciente_id = p.id{filtro_log} ORDER BY l2.id DESC LIMIT 1"
        ")"
        + (reservas_programadas.unir_reservas_para_lectura_sql() if incluir_reservas else "")
    )


def _filtro_log_paciente(tabla: str, ambiente: str, alias: str) -> str:
    if "tabla_pacientes" not in columnas_tabla("log_envios", ambiente):
        return ""
    if tabla in ("pacientes_dev", "pacientes_prod"):
        return f" AND COALESCE({alias}.tabla_pacientes, '') IN ('', '{tabla}')"
    if tabla == reservo_pacientes.TABLA_LISTA_RESERVO:
        return f" AND {alias}.tabla_pacientes = '{tabla}'"
    if not servicio_areas.tabla_valida(tabla):
        raise ValueError("Tabla de pacientes inválida")
    return f" AND {alias}.tabla_pacientes = '{tabla}'"


def _base_reservo_por_nombre(nombre: str | None) -> dict | None:
    """Resuelve un nombre lógico de Reservo sin tratarlo como tabla SQL."""
    valor = str(nombre or "").strip()
    if not re.match(r"^(?:SMPT|MS|MVYS)_", valor, flags=re.IGNORECASE):
        return None
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT id,nombre,clinica_codigo FROM reservo_bases_contacto WHERE nombre=%s",
                        (valor,))
            return cur.fetchone()
    except Exception as exc:
        log_error("resolver base lógica Reservo", exc, solo_tipo=True)
        return None


def expr_respuesta_efectiva(alias: str = "p", tiene_opt_out: bool = True,
                            tiene_manual: bool = False, tabla_log: str | None = None,
                            tiene_interes: bool = False,
                            mostrar_no_interesado: bool = False) -> str:
    """Respuesta de un paciente para saber quién interactuó por WhatsApp.

    Prioridad:
      1. opt-out activo  -> 'baja'
      2. corrección manual (columna respuesta_manual), si existe
      3. baja automática del historial
      4. no interés vigente en la ficha (solo en vistas de pacientes)
      5. respuesta automática del historial o interés en la ficha
      6. 'pendiente'
    En vistas de pacientes se distingue 'no_interesado'; en estadísticas
    sigue contando como una respuesta."""
    baja_opt = f"WHEN {alias}.whatsapp_opt_out = 1 THEN 'baja' " if tiene_opt_out else ""
    manual = (
        f"WHEN {alias}.respuesta_manual IS NOT NULL AND {alias}.respuesta_manual <> '' "
        f"THEN {alias}.respuesta_manual "
        if tiene_manual else ""
    )
    interes = (
        f"WHEN COALESCE({alias}.interesado, 0) = 1 OR "
        f"COALESCE({alias}.no_interesado, 0) = 1 THEN 'respondio' "
        if tiene_interes else ""
    )
    no_interes = (
        f"WHEN COALESCE({alias}.no_interesado, 0) = 1 AND "
        f"COALESCE({alias}.interesado, 0) = 0 THEN 'no_interesado' "
        if tiene_interes and mostrar_no_interesado else ""
    )
    ex = lambda r: (
        f"WHEN EXISTS(SELECT 1 FROM log_envios le WHERE le.paciente_id = {alias}.id"
        f" AND COALESCE(le.plantilla_clave, '') <> 'ajuste_manual'"
        + (f" AND le.tabla_pacientes = '{tabla_log}'" if tabla_log else "")
        + f" AND le.respuesta = '{r}') THEN '{r}' "
    )
    audio = (
        f"WHEN EXISTS(SELECT 1 FROM log_envios la"
        " JOIN whatsapp_conversaciones_mensajes cm"
        " ON cm.wa_phone_id=BINARY la.wa_phone_id"
        " AND cm.telefono_paciente=BINARY la.numero_telefono"
        f" WHERE la.paciente_id={alias}.id AND la.envio_id IS NOT NULL"
        " AND la.estado_envio='enviado' AND cm.tipo='audio' AND cm.recibido>=la.fecha_hora"
        + (f" AND la.tabla_pacientes='{tabla_log}'" if tabla_log else "")
        + ") THEN 'respondio' "
    )
    return (
        "(CASE "
        + baja_opt
        + manual
        + ex("baja")
        + no_interes
        + ex("respondio")
        + audio
        + interes
        + "ELSE 'pendiente' END)"
    )


def _pacientes_baja_bloqueada(cur, tabla: str, ambiente: str, ids: list[int]) -> set[int]:
    """IDs (entre los pedidos) que pidieron la baja con sus propias palabras
    por WhatsApp: no se les puede quitar esa respuesta a mano, solo si el
    propio paciente se retracta (vuelve a escribir mostrando interés)."""
    if not ids or not columna_existe(tabla, "opt_out_explicito", ambiente):
        return set()
    placeholders = ", ".join("%s" for _ in ids)
    cur.execute(
        f"SELECT id FROM {tabla} WHERE id IN ({placeholders})"
        " AND whatsapp_opt_out = 1 AND opt_out_explicito = 1",
        tuple(ids),
    )
    return {r["id"] for r in cur.fetchall()}


def expr_select_pacientes(ambiente: str, tabla: str | None = None, *, incluir_reservas: bool = True) -> str:
    """Genera las expresiones SELECT de la tabla pacientes adaptándose a las
    columnas reales existentes (soporta bases con esquema mínimo). Con `tabla`
    se lee una tabla de area en vez de la del entorno."""
    t = tabla or tabla_pacientes(ambiente)
    cols = columnas_tabla(t, ambiente)
    log_tiene_tabla = "tabla_pacientes" in columnas_tabla("log_envios", ambiente)
    exprs = ["p.id", "p.nombre", "p.apellido", "p.telefono"]
    for campo in ("tratamiento_ultima_atencion", "fecha_ultima_atencion"):
        exprs.append(f"p.{campo}" if campo in cols else f"NULL AS {campo}")
    estado = "COALESCE(NULLIF(p.estado, ''), 'pendiente')" if "estado" in cols else "'pendiente'"
    exprs.append((reservas_programadas.estado_sql(estado) if incluir_reservas else estado) + " AS estado")
    if "fecha_actualizacion" in cols:
        exprs.append("p.fecha_actualizacion")
    else:
        exprs.append("NULL AS fecha_actualizacion")
    exprs.append(
        expr_respuesta_efectiva("p", "whatsapp_opt_out" in cols, "respuesta_manual" in cols,
                                tabla_log=t if (tabla and log_tiene_tabla) else None,
                                tiene_interes={"interesado", "no_interesado"} <= cols,
                                mostrar_no_interesado=True)
        + " AS respuesta"
    )
    exprs.append("COALESCE(l.respuesta, 'pendiente') AS respuesta_ultimo_envio")
    if "whatsapp_opt_out" in cols:
        exprs.append("p.whatsapp_opt_out")
    else:
        exprs.append("0 AS whatsapp_opt_out")
    if "opt_out_explicito" in cols:
        exprs.append("p.opt_out_explicito")
    else:
        exprs.append("0 AS opt_out_explicito")
    if "interesado" in cols:
        exprs.append("COALESCE(p.interesado, 0) AS interesado")
    else:
        exprs.append("0 AS interesado")
    if "no_interesado" in cols:
        exprs.append("COALESCE(p.no_interesado, 0) AS no_interesado")
    else:
        exprs.append("0 AS no_interesado")
    exprs.append("l.id AS ultimo_log_id")
    exprs.append("l.estado_envio AS ultimo_estado_envio")
    exprs.append("l.descripcion_error AS ultimo_error")
    # Fecha y texto del último mensaje que ESCRIBIÓ el paciente (filas de log
    # con plantilla_clave = 'respuesta', que inserta el webhook).
    exprs.append(
        "(SELECT le.fecha_hora FROM log_envios le WHERE le.paciente_id = p.id"
        "  AND le.plantilla_clave = 'respuesta'"
        + _filtro_log_paciente(t, ambiente, "le")
        + " ORDER BY le.id DESC LIMIT 1) AS ultima_respuesta_fecha"
    )
    exprs.append(
        "(SELECT le.mensaje FROM log_envios le WHERE le.paciente_id = p.id"
        "  AND le.plantilla_clave = 'respuesta'"
        + _filtro_log_paciente(t, ambiente, "le")
        + " ORDER BY le.id DESC LIMIT 1) AS ultimo_mensaje_recibido"
    )
    return ", ".join(exprs)


def _numeros_prueba_editables(ambiente: str) -> set[str]:
    """Números autorizados para ajustes manuales en la base de este entorno."""
    clave = "numeros_prueba_dev" if entorno_valido(ambiente) == "desarrollo" else "numeros_prueba_prod"
    return {normalizado for valor in config_get(clave, "").split(",")
            if (normalizado := normalizar_telefono(valor))}


def _restriccion_envio_desarrollo(ambiente: str, tabla_area: str | None = None,
                                  telefono: str | None = None) -> str | None:
    """Regla de salida de emergencia cuando el entorno global es desarrollo.

    En ese modo, ningún rol puede usar una tabla de producción/área y los
    envíos a pacientes_dev se limitan a la lista de números de prueba.
    """
    entorno_global_dev = config_get("entorno", "desarrollo").strip().lower() == "desarrollo"
    es_desarrollo = entorno_valido(ambiente) == "desarrollo"
    if entorno_global_dev and (not es_desarrollo or tabla_area is not None):
        return ("El sistema está en Desarrollo: los envíos masivos solo se permiten "
                "desde pacientes_dev y a números de prueba.")
    if es_desarrollo and telefono is not None:
        normalizado = normalizar_telefono(telefono)
        if normalizado is None or normalizado not in _numeros_prueba_editables("desarrollo"):
            return "Número no autorizado: en Desarrollo solo se envía a números de prueba configurados."
    return None


def _es_numero_prueba_editable(telefono: str | None, permitidos: set[str]) -> bool:
    return normalizar_telefono(telefono or "") in permitidos


def _exigir_numero_prueba_editable(telefono: str | None, permitidos: set[str]) -> None:
    if not _es_numero_prueba_editable(telefono, permitidos):
        raise HTTPException(403, detail="Solo se pueden editar el estado y la respuesta de números de prueba configurados para esta base.")


def _actualizar_huella_baja_manual(cur, telefono: str, respuesta: str,
                                   ambiente: str) -> None:
    """Mantiene la huella en ajustes manuales de números de prueba.

    Un cambio manual puede retirar solo una baja creada manualmente; una baja
    recibida del paciente se libera únicamente cuando vuelve a escribir.
    """
    from snw.seguridad.supresion import (activar_huella_baja, bloquear_huella_baja,
                           limpiar_cerrojos_baja_inactivos, retirar_huella_baja)

    numero = normalizar_telefono(telefono or "")
    if not numero:
        return
    huella, activa = bloquear_huella_baja(cur, numero)
    temporales = [] if activa else [huella]
    cur.execute("SELECT estado FROM supresion_telefonos WHERE huella=%s FOR UPDATE",
                (huella,))
    permanente = cur.fetchone()
    if respuesta == "baja":
        if not permanente or permanente.get("estado") == "exento":
            activar_huella_baja(cur, huella, origen="manual")
            temporales.clear()
    elif activa:
        cur.execute("SELECT origen FROM pacientes_baja_huellas"
                    " WHERE huella=%s AND activo=1 FOR UPDATE", (huella,))
        origen = (cur.fetchone() or {}).get("origen")
        if origen == "manual":
            indice = servicio_areas.indice_pacientes_por_telefono(
                cur, ambiente, telefonos_objetivo={numero})
            tiene_baja_explicita = any(
                servicio_areas._baja_con_candado(cur, tabla, ids, ambiente)
                for tabla, ids in indice.get(numero, {}).items()
            )
            if not tiene_baja_explicita:
                retirar_huella_baja(cur, huella)
                temporales.clear()
    limpiar_cerrojos_baja_inactivos(cur, temporales)


def _propagar_baja_manual_a_pruebas(cur, telefono: str, tabla_origen: str,
                                    ambiente: str, indice: dict | None = None) -> dict:
    """Propaga un ajuste manual solo a otras copias donde el número también
    esté configurado como prueba; el webhook conserva su propagación global."""
    numero = normalizar_telefono(telefono or "")
    if not numero:
        return {"bases": [], "omitidos": 0}
    indice = indice if indice is not None else servicio_areas.indice_pacientes_por_telefono(cur, ambiente)
    dev = _numeros_prueba_editables("desarrollo")
    prod = _numeros_prueba_editables("produccion")
    coincidencias = {
        tabla: ids for tabla, ids in indice.get(numero, {}).items()
        if numero in (dev if tabla == "pacientes_dev" else prod)
    }
    return servicio_areas.propagar_a_todas_las_bases(
        cur, numero, respuesta="baja", excluir=tabla_origen, ambiente=ambiente,
        indice={numero: coincidencias})


def _tabla_lectura_pacientes(sesion: dict, ambiente: str, area_id: int | None) -> tuple[str, dict | None]:
    # Con área basta estar asignado; sin ella se exige permiso de pacientes.
    if area_id is not None:
        return _resolver_tabla_pacientes(sesion, ambiente, area_id)
    if not tiene_permiso(sesion, "pacientes"):
        raise HTTPException(403, detail="No tienes permiso para acceder a esta sección.")
    return _resolver_tabla_pacientes(sesion, ambiente, None)


def _presentar_filas_pacientes(filas: list[dict], t: str, ambiente: str,
                               esp: dict | None, sesion: dict) -> list[dict]:
    """Aplica la misma visibilidad y máscara tanto a la lectura completa como a la paginada."""
    puede_ver_datos = tiene_permiso(sesion, "pacientes_ver_datos")
    numeros_editables = _numeros_prueba_editables("produccion" if esp else ambiente)
    numeros_prueba_prod = _numeros_prueba_editables("produccion") if t == "pacientes_dev" else set()
    for f in filas:
        f["editable"] = _es_numero_prueba_editable(f.get("telefono"), numeros_editables)
        f["autorizado_prueba"] = t == "pacientes_dev" and f["editable"]
        if t == "pacientes_dev":
            f["autorizado_prueba_prod"] = _es_numero_prueba_editable(f.get("telefono"), numeros_prueba_prod)
        f["datos_completos"] = puede_ver_datos
        if not f["datos_completos"]:
            _ocultar_datos_paciente(f)
        fecha = f.pop("fecha_actualizacion", None)
        f["actualizado"] = fecha.strftime("%d-%m-%Y %H:%M") if fecha else "—"
        ultima_atencion = f.get("fecha_ultima_atencion")
        if ultima_atencion and hasattr(ultima_atencion, "strftime"):
            f["fecha_ultima_atencion"] = ultima_atencion.strftime("%d-%m-%Y")
        fr = f.get("ultima_respuesta_fecha")
        f["ultima_respuesta_fecha"] = fr.strftime("%d-%m-%Y %H:%M") if fr else None
    return filas


def listar_pacientes(q: str | None = Query(None), ambiente: str = Query("produccion"),
                     area_id: int | None = Query(None),
                     sesion: dict = Depends(sesion_actual)):
    t, esp = _tabla_lectura_pacientes(sesion, ambiente, area_id)
    sql = "SELECT " + expr_select_pacientes(ambiente, tabla=t) + from_pacientes(ambiente, tabla=t)
    sql += " ORDER BY p.id"

    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(sql)
        # PyMySQL devuelve fetchall() como tupla; más abajo se ordena la lista.
        filas = list(cur.fetchall() or [])

    _presentar_filas_pacientes(filas, t, ambiente, esp, sesion)
    if q and q.strip():
        texto = q.strip().casefold()
        filas = [f for f in filas if texto in f["nombre"].casefold()
                 or texto in f["telefono"].casefold()]
    # El backend ordena antes de que la interfaz filtre y pagine: los números
    # de prueba quedan siempre primero, también tras recargar o buscar.
    filas.sort(key=lambda f: (not f["editable"], f["id"]))
    return filas


def _expresiones_filtro_pacientes(t: str, ambiente: str) -> tuple[str, str, str, str]:
    cols = columnas_tabla(t, ambiente)
    estado = "COALESCE(NULLIF(p.estado, ''), 'pendiente')" if "estado" in cols else "'pendiente'"
    respuesta = expr_respuesta_efectiva(
        "p", "whatsapp_opt_out" in cols, "respuesta_manual" in cols,
        tabla_log=t if "tabla_pacientes" in columnas_tabla("log_envios", ambiente) else None,
        tiene_interes={"interesado", "no_interesado"} <= cols, mostrar_no_interesado=True)
    interesado = "COALESCE(p.interesado, 0)" if "interesado" in cols else "0"
    no_interesado = "COALESCE(p.no_interesado, 0)" if "no_interesado" in cols else "0"
    return reservas_programadas.estado_sql(estado), respuesta, interesado, no_interesado


def _filtro_pagina_pacientes(t: str, ambiente: str, sesion: dict, q: str,
                            estado: str, respuesta: str, interes: str) -> tuple[str, tuple]:
    ex_estado, ex_respuesta, ex_interes, ex_no_interes = _expresiones_filtro_pacientes(t, ambiente)
    condiciones = []
    valores = []
    if estado != "todos":
        condiciones.append(f"{ex_estado} = %s")
        valores.append(estado)
    if respuesta != "todas":
        condiciones.append(f"{ex_respuesta} = %s")
        valores.append(respuesta)
    if interes != "todos":
        condiciones.append(f"{ex_interes if interes == 'interesado' else ex_no_interes} = 1")
    if q.strip():
        texto = q.strip().lower()
        acceso = "1" if tiene_permiso(sesion, "pacientes_ver_datos") else "0"
        iniciales = "CONCAT(LEFT(p.nombre, 1), '. ', LEFT(p.apellido, 1), '.')"
        telefono_oculto = ("CASE WHEN p.telefono REGEXP "
                           "'^([+]569[0-9]{8}|569[0-9]{8}|56[0-9]{8}|9[0-9]{7,8})$'"
                           " THEN CONCAT('+569 **** *', RIGHT(p.telefono, 3)) ELSE '—' END")
        condiciones.append(
            f"(({acceso} AND (LOCATE(%s, LOWER(CONCAT_WS(' ', p.nombre, p.apellido))) > 0"
            " OR LOCATE(%s, LOWER(p.telefono)) > 0))"
            f" OR (NOT ({acceso}) AND (LOCATE(%s, LOWER({iniciales})) > 0"
            f" OR LOCATE(%s, LOWER({telefono_oculto})) > 0)))")
        valores.extend((texto, texto, texto, texto))
    return (" WHERE " + " AND ".join(condiciones) if condiciones else ""), tuple(valores)


def listar_pacientes_pagina(ambiente: str = Query("produccion"),
                           area_id: int | None = Query(None),
                           pagina: int = Query(1, ge=1, le=1000000),
                           limite: int = Query(10, ge=10, le=100),
                           q: str = Query("", max_length=100),
                           estado: str = Query("todos"),
                           respuesta: str = Query("todas"),
                           interes: str = Query("todos"),
                           incluir_total: bool = Query(True),
                           incluir_resumen: bool = Query(False),
                           sesion: dict = Depends(sesion_actual)):
    """Solo los registros de la página solicitada; totales agregados sin listar PII."""
    t, esp = _tabla_lectura_pacientes(sesion, ambiente, area_id)
    if estado not in ("todos", "pendiente", "programado", "enviado", "error") or \
       respuesta not in ("todas", "pendiente", "respondio", "no_interesado", "baja") or \
       interes not in ("todos", "interesado", "no_interesado"):
        raise HTTPException(422, detail="Filtro de pacientes inválido.")
    filtro_sql, args = _filtro_pagina_pacientes(t, ambiente, sesion, q, estado, respuesta, interes)
    union_reservas = reservas_programadas.unir_reservas_para_lectura_sql()
    union_filtro = union_reservas if estado != "todos" else ""
    numeros_editables = _numeros_prueba_editables("produccion" if esp else ambiente)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        if incluir_resumen:
            ex_estado, ex_respuesta, ex_interes, ex_no_interes = _expresiones_filtro_pacientes(t, ambiente)
            cur.execute(
                "SELECT COUNT(*) AS total,"
                f" SUM({ex_estado} = 'pendiente') AS pendiente,"
                f" SUM({ex_estado} = 'programado') AS programado,"
                f" SUM({ex_estado} = 'enviado') AS enviado,"
                f" SUM({ex_estado} = 'error') AS error,"
                f" SUM({ex_respuesta} = 'pendiente') AS sin_respuesta,"
                f" SUM({ex_respuesta} = 'baja') AS baja,"
                f" SUM({ex_interes} = 1) AS interesado,"
                f" SUM({ex_no_interes} = 1) AS no_interesado"
                f" FROM {t} p{union_reservas}")
            resumen = {k: int(v or 0) for k, v in (cur.fetchone() or {}).items()}
        else:
            resumen = None
        total = None
        if incluir_total:
            if not filtro_sql and resumen is not None:
                total = resumen.get("total", 0)
            else:
                cur.execute(f"SELECT COUNT(*) AS total FROM {t} p{union_filtro}{filtro_sql}", args)
                total = int((cur.fetchone() or {}).get("total") or 0)
        orden = "p.id"
        orden_args = ()
        if numeros_editables:
            marcadores = ", ".join("%s" for _ in numeros_editables)
            orden = f"CASE WHEN p.telefono IN ({marcadores}) THEN 0 ELSE 1 END, p.id"
            orden_args = tuple(sorted(numeros_editables))
        # Elegir primero IDs evita calcular el último envío y los mensajes
        # correlacionados de los miles de registros que no están en pantalla.
        cur.execute(f"SELECT p.id FROM {t} p{union_filtro}{filtro_sql}"
                    f" ORDER BY {orden} LIMIT %s OFFSET %s",
                    (*args, *orden_args, limite, (pagina - 1) * limite))
        ids = [int(f["id"]) for f in (cur.fetchall() or [])]
        if ids:
            marcadores_ids = ", ".join("%s" for _ in ids)
            sql = ("SELECT " + expr_select_pacientes(ambiente, tabla=t)
                   + from_pacientes(ambiente, tabla=t)
                   + f" WHERE p.id IN ({marcadores_ids})")
            cur.execute(sql, tuple(ids))
            por_id = {int(f["id"]): f for f in (cur.fetchall() or [])}
            filas = [por_id[pid] for pid in ids if pid in por_id]
        else:
            filas = []
    _presentar_filas_pacientes(filas, t, ambiente, esp, sesion)
    return {"pacientes": filas, "total": total, "resumen": resumen}


class PacientePruebaIn(BaseModel):
    nombre: str
    apellido: str = ""
    telefono: str


def crear_paciente_prueba(body: PacientePruebaIn, sesion: dict = Depends(solo_admin)):
    """Alta individual exclusivamente en pacientes_dev, sin alterar otras bases."""
    nombre = body.nombre.strip()
    apellido = body.apellido.strip()
    telefono = normalizar_telefono(body.telefono)
    if not nombre or len(nombre) > 150 or len(apellido) > 150:
        raise HTTPException(422, detail="Ingresa un nombre válido (máximo 150 caracteres por campo).")
    if telefono is None:
        raise HTTPException(422, detail="Ingresa un celular chileno válido, por ejemplo +56912345678.")
    if esta_suprimido(telefono):
        raise HTTPException(409, detail="Este número pidió ser eliminado y no puede volver a incorporarse.")
    usuario_id = servicio_areas.usuario_id_por_correo(sesion.get("usuario", ""))
    if usuario_id is None:
        raise HTTPException(403, detail="No se pudo identificar la cuenta que incorpora el registro.")
    with conectar("desarrollo") as conn, conn.cursor() as cur:
        cur.execute("SELECT id, telefono FROM pacientes_dev FOR UPDATE")
        if any(normalizar_telefono(f.get("telefono") or "") == telefono for f in cur.fetchall()):
            raise HTTPException(409, detail="Ese número ya existe en la base de desarrollo.")
        cur.execute(
            "INSERT INTO pacientes_dev (nombre, apellido, telefono, estado, whatsapp_opt_out, interesado)"
            " VALUES (%s, %s, %s, 'pendiente', 0, 0)",
            (nombre, apellido, telefono),
        )
        paciente_id = cur.lastrowid
        cur.execute(
            "INSERT INTO paciente_csv_accesos (tabla_pacientes, paciente_id, usuario_id)"
            " VALUES ('pacientes_dev', %s, %s)",
            (paciente_id, usuario_id),
        )
        conn.commit()
    auditoria_registrar(sesion.get("usuario", ""), "paciente_prueba_creado",
                        f"pacientes_dev:{paciente_id}", f"Celular terminado en {telefono[-4:]}")
    return {"id": paciente_id, "nombre": nombre, "apellido": apellido, "telefono": telefono,
            "autorizado": telefono in _numeros_prueba_editables("desarrollo")}


def autorizar_numero_paciente_prueba(paciente_id: int, sesion: dict = Depends(solo_admin)):
    """Autoriza en ambas listas el teléfono de un registro de desarrollo."""
    with conectar("desarrollo") as conn, conn.cursor() as cur:
        cur.execute("SELECT telefono FROM pacientes_dev WHERE id = %s", (paciente_id,))
        fila = cur.fetchone()
    if not fila:
        raise HTTPException(404, detail="Paciente de prueba no encontrado.")
    telefono = normalizar_telefono(fila.get("telefono") or "")
    if telefono is None:
        raise HTTPException(422, detail="El paciente no tiene un celular válido.")
    if esta_suprimido(telefono):
        raise HTTPException(409, detail="Este número pidió ser eliminado y no puede autorizarse.")
    agregados = agregar_numero_prueba_ambos(telefono)
    if any(agregados.values()):
        auditoria_registrar(sesion.get("usuario", ""), "numero_prueba_agregado",
                            f"pacientes_dev:{paciente_id}",
                            f"Celular terminado en {telefono[-4:]} · listas: "
                            + ", ".join(a for a, nuevo in agregados.items() if nuevo))
    return {"ok": True, "agregado": any(agregados.values()), "agregado_en": agregados}


def quitar_autorizacion_numero_paciente_prueba(paciente_id: int,
                                               sesion: dict = Depends(solo_admin)):
    """Quita el celular de ambas listas de prueba; conserva el registro."""
    with conectar("desarrollo") as conn, conn.cursor() as cur:
        cur.execute("SELECT telefono FROM pacientes_dev WHERE id = %s", (paciente_id,))
        fila = cur.fetchone()
    if not fila:
        raise HTTPException(404, detail="Paciente de prueba no encontrado.")
    telefono = normalizar_telefono(fila.get("telefono") or "")
    if telefono is None:
        raise HTTPException(422, detail="El paciente no tiene un celular válido.")
    quitados = quitar_numero_prueba_ambos(telefono)
    if any(quitados.values()):
        auditoria_registrar(sesion.get("usuario", ""), "numero_prueba_quitado",
                            f"pacientes_dev:{paciente_id}",
                            f"Celular terminado en {telefono[-4:]} · listas: "
                            + ", ".join(a for a, quitado in quitados.items() if quitado))
    return {"ok": True, "quitado": any(quitados.values()), "quitado_de": quitados}


class EstadoPacienteIn(BaseModel):
    estado: str


class RespuestaIn(BaseModel):
    respuesta: str


def _validar_respuesta_manual(respuesta: str, sesion: dict) -> None:
    """'Respondió' manual solo para desarrolladores; el número de prueba se
    comprueba después contra la base concreta en los dos endpoints."""
    permitidas = (("pendiente", "baja", "respondio")
                 if sesion.get("rol") == "desarrollador" else ("pendiente", "baja"))
    if respuesta not in permitidas:
        raise HTTPException(400, detail="Respuesta inválida. Use: " + ", ".join(permitidas))


class EstadoPacientesBulkIn(BaseModel):
    pacientes: list[int]
    estado: str


class SincronizarPacientesIn(BaseModel):
    base: str = Field(pattern=r"^(?:prod|(?:esp|reservo):[1-9][0-9]{0,9})$")


def sincronizar_pacientes(body: SincronizarPacientesIn, sesion: dict = Depends(solo_admin)):
    """Sincroniza todas las bases compatibles de la clínica de la base abierta."""
    tipo, _, identificador = body.base.partition(":")
    if tipo == "reservo":
        origen = (reservo_pacientes.TABLA_LISTA_RESERVO, int(identificador))
    else:
        tabla, _ = _resolver_tabla_pacientes(sesion, "produccion", int(identificador) if identificador else None)
        origen = (tabla, None)
    with conectar("produccion") as conn, conn.cursor() as cur, sincronizar_estados.bloquear(cur) as tomado:
        if not tomado:
            raise HTTPException(409, detail="Ya hay una sincronización en curso. Inténtalo cuando termine.")
        espera = sincronizar_estados.segundos_de_espera(cur)
        if espera:
            raise HTTPException(
                429, detail=f"Espera {espera} s antes de iniciar otra sincronización.",
                headers={"Retry-After": str(espera)},
            )
        clinica, bases = sincronizar_estados.grupo_de_base(cur, origen)
        if not clinica:
            raise HTTPException(422, detail="No se pudo identificar la clínica de esta base. Revisa su asignación.")
        if len(bases) < 2:
            raise HTTPException(422, detail="No hay otras bases compatibles de esta clínica para sincronizar.")
        cambios = sincronizar_estados.propagar_enviados(cur, sorted(bases))
        detalle = [{"nombre": bases[base], "clinica": clinica, **resultado} for base, resultado in cambios.items()]
        sincronizar_estados.registrar_historial(cur, detalle)
        conn.commit()
    actualizados = sum(base["actualizados"] for base in detalle)
    auditoria_registrar(sesion.get("usuario", ""), "pacientes_sincronizados", "pacientes",
                        f"{clinica}: {len(bases)} bases; {actualizados} fichas actualizadas")
    return {"actualizados": actualizados, "clinica": clinica, "bases": len(bases)}


def historial_sincronizaciones_pacientes(pagina: int = Query(1, ge=1),
                                        limite: int = Query(10, ge=1, le=100),
                                        sesion: dict = Depends(solo_admin)):
    with conectar("produccion") as conn, conn.cursor() as cur:
        return sincronizar_estados.listar_historial(cur, pagina, limite)


def actualizar_estado_pacientes(body: EstadoPacientesBulkIn, ambiente: str = Query("produccion"),
                                area_id: int | None = Query(None),
                                sesion: dict = Depends(exigir("pacientes"))):
    """Cambia el estado de varios pacientes de una sola vez (selección en
    Base de datos). Misma validación y permiso que el ajuste individual."""
    if not body.pacientes:
        raise HTTPException(400, detail="No se seleccionó ningún paciente")
    if body.estado not in ("pendiente", "enviado", "error"):
        raise HTTPException(400, detail="Estado inválido. Use: pendiente, enviado o error")
    t, _esp = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    numeros_editables = _numeros_prueba_editables("produccion" if _esp else ambiente)
    placeholders = ", ".join("%s" for _ in body.pacientes)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT id, telefono FROM {t} WHERE id IN ({placeholders})", tuple(body.pacientes))
        filas = cur.fetchall()
        encontrados = [r["id"] for r in filas]
        if not encontrados:
            raise HTTPException(404, detail="No se encontró ninguno de los pacientes seleccionados")
        for fila in filas:
            _exigir_numero_prueba_editable(fila.get("telefono"), numeros_editables)
        if columna_existe(t, "estado", ambiente):
            placeholders_enc = ", ".join("%s" for _ in encontrados)
            cur.execute(
                f"UPDATE {t} SET estado = %s WHERE id IN ({placeholders_enc})",
                (body.estado, *encontrados),
            )
            conn.commit()
    return {"ok": True, "actualizados": len(encontrados)}


class RespuestaPacientesBulkIn(BaseModel):
    pacientes: list[int]
    respuesta: str


def actualizar_respuesta_pacientes(body: RespuestaPacientesBulkIn, ambiente: str = Query("produccion"),
                                   area_id: int | None = Query(None),
                                   sesion: dict = Depends(exigir("pacientes"))):
    """Ajuste manual de la respuesta de varios pacientes a la vez (mismo efecto
    que el ajuste individual: 'baja' activa el opt-out y quita el interés)."""
    if not body.pacientes:
        raise HTTPException(400, detail="No se seleccionó ningún paciente")
    _validar_respuesta_manual(body.respuesta, sesion)
    t, _esp = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    numeros_editables = _numeros_prueba_editables("produccion" if _esp else ambiente)
    tiene_manual = columna_existe(t, "respuesta_manual", ambiente)
    tiene_interesado = columna_existe(t, "interesado", ambiente)
    placeholders = ", ".join("%s" for _ in body.pacientes)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT id, telefono FROM {t} WHERE id IN ({placeholders})", tuple(body.pacientes))
        filas = cur.fetchall()
        encontrados = [r["id"] for r in filas]
        if not encontrados:
            raise HTTPException(404, detail="No se encontró ninguno de los pacientes seleccionados")
        for fila in filas:
            _exigir_numero_prueba_editable(fila.get("telefono"), numeros_editables)

        for telefono in sorted({normalizar_telefono(r.get("telefono") or "")
                                for r in filas} - {None}):
            _actualizar_huella_baja_manual(cur, telefono, body.respuesta, ambiente)

        bloqueados: set[int] = set()
        if body.respuesta != "baja":
            bloqueados = _pacientes_baja_bloqueada(cur, t, ambiente, encontrados)
            encontrados = [pid for pid in encontrados if pid not in bloqueados]
        if not encontrados:
            raise HTTPException(
                409,
                detail="Los pacientes seleccionados pidieron la baja con sus propias palabras por "
                       "WhatsApp: no se les puede quitar esa respuesta a mano.",
            )
        placeholders_enc = ", ".join("%s" for _ in encontrados)

        cur.execute(
            f"UPDATE {t} SET whatsapp_opt_out = %s WHERE id IN ({placeholders_enc})",
            (1 if body.respuesta == "baja" else 0, *encontrados),
        )
        if body.respuesta == "baja" and tiene_interesado:
            cur.execute(f"UPDATE {t} SET interesado = 0 WHERE id IN ({placeholders_enc})", tuple(encontrados))
        if tiene_manual:
            cur.execute(
                f"UPDATE {t} SET respuesta_manual = %s WHERE id IN ({placeholders_enc})",
                (body.respuesta, *encontrados),
            )
        # Al simular «respondió» se limpia una baja manual antigua; las bajas
        # explícitas por WhatsApp ya quedaron excluidas de estos IDs.
        if body.respuesta != "baja":
            cond_log, args_log = _cond_tabla_log_segura(t if _esp else None, ambiente)
            cur.execute(
                "UPDATE log_envios SET respuesta = 'pendiente'"
                f" WHERE paciente_id IN ({placeholders_enc}) AND respuesta = 'baja'"
                f" {cond_log}",
                (*encontrados, *args_log),
            )
        elif not tiene_manual:
            # Esquema antiguo sin columna: se conserva el mecanismo por log
            # (una fila por paciente, no se puede hacer en un solo UPDATE).
            for pid in encontrados:
                cur.execute(
                    "INSERT INTO log_envios (paciente_id, nombre_paciente, numero_telefono,"
                    " mensaje, plantilla_clave, estado_envio, respuesta)"
                    f" SELECT id, nombre, telefono, %s, 'ajuste_manual', 'enviado', %s"
                    f" FROM {t} WHERE id = %s",
                    (f"[Ajuste manual · {sesion.get('nombre', 'admin')}]", body.respuesta, pid),
                )
        # La baja manual solo se propaga a copias donde el número también sea
        # de prueba; el webhook conserva la propagación global.
        otras: list[dict] = []
        if body.respuesta == "baja":
            cur.execute(f"SELECT telefono FROM {t} WHERE id IN ({placeholders_enc})",
                        tuple(encontrados))
            telefonos = {r["telefono"] for r in cur.fetchall() if r.get("telefono")}
            por_base: dict[str, dict] = {}
            indice = servicio_areas.indice_pacientes_por_telefono(cur, ambiente)
            for tel in telefonos:
                res = _propagar_baja_manual_a_pruebas(cur, tel, t, ambiente, indice)
                for b in res.get("bases") or []:
                    acc = por_base.setdefault(b["tabla"], {"tabla": b["tabla"], "actualizados": 0})
                    acc["actualizados"] += b["actualizados"]
            for b in por_base.values():
                b["nombre"] = servicio_areas.nombre_de_tabla(b["tabla"])
                otras.append(b)
        conn.commit()
    return {"ok": True, "actualizados": len(encontrados), "bloqueados": len(bloqueados),
            "otras_bases": otras}


def actualizar_paciente(paciente_id: int, body: EstadoPacienteIn,
                        ambiente: str = Query("produccion"),
                        area_id: int | None = Query(None),
                        sesion: dict = Depends(exigir("pacientes"))):
    if body.estado not in ("pendiente", "enviado", "error"):
        raise HTTPException(400, detail="Estado inválido. Use: pendiente, enviado o error")
    t, _esp = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    numeros_editables = _numeros_prueba_editables("produccion" if _esp else ambiente)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT id, telefono FROM {t} WHERE id = %s", (paciente_id,))
        paciente = cur.fetchone()
        if not paciente:
            raise HTTPException(404, detail="Paciente no encontrado")
        _exigir_numero_prueba_editable(paciente.get("telefono"), numeros_editables)
        if columna_existe(t, "estado", ambiente):
            cur.execute(f"UPDATE {t} SET estado = %s WHERE id = %s", (body.estado, paciente_id))
            conn.commit()
        cur.execute(
            "SELECT " + expr_select_pacientes(ambiente, tabla=t) + from_pacientes(ambiente, tabla=t) + " WHERE p.id = %s",
            (paciente_id,),
        )
        fila = cur.fetchone()
        fila["editable"] = _es_numero_prueba_editable(fila.get("telefono"), numeros_editables)
        fila["datos_completos"] = tiene_permiso(sesion, "pacientes_ver_datos")
        if not fila["datos_completos"]:
            _ocultar_datos_paciente(fila)
        fecha = fila.pop("fecha_actualizacion", None)
        fila["actualizado"] = fecha.strftime("%d-%m-%Y %H:%M") if fecha else "—"
        return fila


def actualizar_respuesta_paciente(paciente_id: int, body: RespuestaIn,
                                  ambiente: str = Query("produccion"),
                                  area_id: int | None = Query(None),
                                  sesion: dict = Depends(exigir("pacientes"))):
    """Ajuste manual de la respuesta de un paciente (fallback si el webhook no
    llegó, o si el paciente avisó por otro canal). 'baja' activa el opt-out."""
    _validar_respuesta_manual(body.respuesta, sesion)
    t, _esp = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    numeros_editables = _numeros_prueba_editables("produccion" if _esp else ambiente)
    tiene_manual = columna_existe(t, "respuesta_manual", ambiente)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"SELECT id, telefono FROM {t} WHERE id = %s", (paciente_id,))
        paciente = cur.fetchone()
        if not paciente:
            raise HTTPException(404, detail="Paciente no encontrado")
        _exigir_numero_prueba_editable(paciente.get("telefono"), numeros_editables)

        _actualizar_huella_baja_manual(cur, paciente.get("telefono"),
                                       body.respuesta, ambiente)

        if body.respuesta != "baja" and _pacientes_baja_bloqueada(cur, t, ambiente, [paciente_id]):
            raise HTTPException(
                409,
                detail="Este paciente pidió la baja con sus propias palabras por WhatsApp: no se "
                       "puede quitar esa respuesta a mano. Solo se revierte si el paciente vuelve "
                       "a escribir mostrando interés.",
            )

        cur.execute(
            f"UPDATE {t} SET whatsapp_opt_out = %s WHERE id = %s",
            (1 if body.respuesta == "baja" else 0, paciente_id),
        )
        # Al marcar 'baja' se quita la marca de interés.
        if body.respuesta == "baja" and columna_existe(t, "interesado", ambiente):
            cur.execute(f"UPDATE {t} SET interesado = 0 WHERE id = %s", (paciente_id,))
        # La corrección manual gana sobre la señal automática 'pegajosa'.
        if tiene_manual:
            cur.execute(
                f"UPDATE {t} SET respuesta_manual = %s WHERE id = %s",
                (body.respuesta, paciente_id),
            )
        # Deshace un 'baja' anterior al pasar a pendiente o simular respuesta.
        if body.respuesta != "baja":
            cond_log, args_log = _cond_tabla_log_segura(t if _esp else None, ambiente)
            cur.execute(
                "UPDATE log_envios SET respuesta = 'pendiente'"
                " WHERE paciente_id = %s AND respuesta = 'baja'"
                f" {cond_log}",
                (paciente_id, *args_log),
            )
        elif not tiene_manual:
            # Esquema antiguo sin columna: se conserva el mecanismo por log.
            cur.execute(
                "INSERT INTO log_envios (paciente_id, nombre_paciente, numero_telefono,"
                " mensaje, plantilla_clave, estado_envio, respuesta)"
                f" SELECT id, nombre, telefono, %s, 'ajuste_manual', 'enviado', %s"
                f" FROM {t} WHERE id = %s",
                (f"[Ajuste manual · {sesion.get('nombre', 'admin')}]", body.respuesta, paciente_id),
            )
        conn.commit()

        cur.execute(
            "SELECT " + expr_select_pacientes(ambiente, tabla=t) + from_pacientes(ambiente, tabla=t) + " WHERE p.id = %s",
            (paciente_id,),
        )
        fila = cur.fetchone()
    fecha = fila.pop("fecha_actualizacion", None)
    fila["actualizado"] = fecha.strftime("%d-%m-%Y %H:%M") if fecha else "—"
    fr = fila.get("ultima_respuesta_fecha")
    fila["ultima_respuesta_fecha"] = fr.strftime("%d-%m-%Y %H:%M") if fr else None
    fila["editable"] = _es_numero_prueba_editable(fila.get("telefono"), numeros_editables)
    # La baja manual se replica solo donde este número también sea de prueba.
    if body.respuesta == "baja":
        fila["otras_bases"] = _propagar_baja_otras_bases(t, fila.get("telefono"), ambiente)
    fila["datos_completos"] = tiene_permiso(sesion, "pacientes_ver_datos")
    if not fila["datos_completos"]:
        _ocultar_datos_paciente(fila)
    return fila


def _propagar_baja_otras_bases(tabla: str, telefono: str | None, ambiente: str) -> list[dict]:
    """Da de baja al mismo número en otras bases donde también sea de prueba."""
    if not telefono:
        return []
    with conectar(ambiente) as conn, conn.cursor() as cur:
        indice = servicio_areas.indice_pacientes_por_telefono(cur, ambiente)
        res = _propagar_baja_manual_a_pruebas(cur, telefono, tabla, ambiente, indice)
        conn.commit()
    detalle = res.get("bases") or []
    for b in detalle:
        b["nombre"] = servicio_areas.nombre_de_tabla(b["tabla"])
    return detalle


ETIQUETAS_RESPUESTA = (
    "interes", "consulta", "desinteres", "lenguaje_ofensivo", "baja_solicitada",
    "respuesta_automatica", "requiere_revision", "confirmacion",
    "cancelacion", "resuelto",
)


class EtiquetasRespuestaIn(BaseModel):
    etiquetas: list[str]


def _cond_mensajes_ficha(tabla: str, ambiente: str) -> tuple[str, tuple]:
    cond, args = _cond_tabla_log_segura(tabla, ambiente)
    if tabla in ("pacientes_prod", "pacientes_dev"):
        # Las fichas de ambos entornos pueden compartir el mismo ID. Para
        # filas históricas sin tabla, comprobar también el teléfono.
        coincide = (
            f"EXISTS (SELECT 1 FROM {tabla} ficha WHERE ficha.id=log_envios.paciente_id"
            " AND BINARY REPLACE(REPLACE(ficha.telefono, '+', ''), ' ', '')"
            " = BINARY REPLACE(REPLACE(log_envios.numero_telefono, '+', ''), ' ', ''))"
        )
        cond += f" AND (tabla_pacientes=%s OR {coincide})" if cond else f" AND {coincide}"
        if args:
            args += (tabla,)
    return cond, args


def etiquetar_mensaje_paciente(paciente_id: int, mensaje_id: int, body: EtiquetasRespuestaIn,
                              ambiente: str = Query("produccion"),
                              area_id: int | None = Query(None),
                              sesion: dict = Depends(sesion_actual)):
    """Anotación manual; nunca cambia la baja ni las decisiones automáticas."""
    etiquetas = list(dict.fromkeys(body.etiquetas))
    if len(etiquetas) > len(ETIQUETAS_RESPUESTA) or any(
            not isinstance(e, str) or e not in ETIQUETAS_RESPUESTA for e in etiquetas):
        raise HTTPException(422, detail="Etiqueta no permitida.")
    # Una revisión pendiente deja de serlo al asignar una etiqueta concreta.
    if "requiere_revision" in etiquetas and len(etiquetas) > 1:
        etiquetas.remove("requiere_revision")
    if area_id is None and not (tiene_permiso(sesion, "historial") or tiene_permiso(sesion, "pacientes")):
        raise HTTPException(403, detail="No tienes permiso para acceder a esta sección.")
    tabla, _ = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    if not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para etiquetar mensajes de pacientes.")
    cond_log, args_log = _cond_mensajes_ficha(tabla, ambiente)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM log_envios WHERE id = %s AND paciente_id = %s"
            " AND plantilla_clave = 'respuesta'" + f" {cond_log}",
            (mensaje_id, paciente_id, *args_log),
        )
        if not cur.fetchone():
            raise HTTPException(404, detail="Respuesta no encontrada.")
        # También se conserva una selección vacía: es una revisión manual y
        # no debe reaparecer la sugerencia automática al volver a abrir.
        cur.execute(
            "INSERT INTO respuesta_etiquetas (log_envio_id, etiquetas, origen, actualizado_por)"
            " VALUES (%s, %s, 'manual', %s) ON DUPLICATE KEY UPDATE"
            " etiquetas = VALUES(etiquetas), origen = 'manual',"
            " actualizado_por = VALUES(actualizado_por)",
            (mensaje_id, json.dumps(etiquetas), sesion.get("usuario") or ""),
        )
        conn.commit()
    auditoria_registrar(sesion.get("usuario", ""), "respuesta_etiquetada",
                       f"mensaje:{mensaje_id}", f"{len(etiquetas)} etiqueta(s)")
    return {"id": mensaje_id, "etiquetas": etiquetas, "origen_etiquetas": "manual"}


def mensajes_paciente(paciente_id: int, ambiente: str = Query("produccion"),
                      area_id: int | None = Query(None),
                      sesion: dict = Depends(sesion_actual)):
    """Mensajes completos para cuentas con permiso y acceso a la base/área."""
    if not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para ver datos completos de pacientes.")
    if area_id is not None:
        t, _esp = _resolver_tabla_pacientes(sesion, ambiente, area_id)
    else:
        if not (tiene_permiso(sesion, "historial") or tiene_permiso(sesion, "pacientes")):
            raise HTTPException(403, detail="No tienes permiso para acceder a esta sección.")
        t, _esp = _resolver_tabla_pacientes(sesion, ambiente, None)
    cols = columnas_tabla(t, ambiente)
    tiene_opt = "whatsapp_opt_out" in cols
    tiene_int = "interesado" in cols
    re_expr = expr_respuesta_efectiva("p", tiene_opt, "respuesta_manual" in cols,
                                      tabla_log=t if (_esp and "tabla_pacientes" in columnas_tabla("log_envios", ambiente)) else None,
                                      tiene_interes={"interesado", "no_interesado"} <= cols,
                                      mostrar_no_interesado=True)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT p.id, p.nombre, p.apellido, p.telefono,"
            f" {'p.whatsapp_opt_out' if tiene_opt else '0'} AS whatsapp_opt_out,"
            f" {'COALESCE(p.interesado, 0)' if tiene_int else '0'} AS interesado,"
            f" {re_expr} AS respuesta"
            f" FROM {t} p WHERE p.id = %s",
            (paciente_id,),
        )
        pac = cur.fetchone()
        if not pac:
            raise HTTPException(404, detail="Paciente no encontrado")
        cond_log, args_log = _cond_mensajes_ficha(t, ambiente)
        cur.execute(
            "SELECT id, fecha_hora, mensaje, plantilla_clave, estado_envio, descripcion_error, wa_phone_id, whatsapp_message_id"
            " FROM log_envios WHERE paciente_id = %s"
            "   AND ((mensaje IS NOT NULL AND mensaje <> '') OR plantilla_clave = 'respuesta')"
            "   AND COALESCE(plantilla_clave, '') <> 'ajuste_manual'"
            f"   {cond_log}"
            " ORDER BY id",
            (paciente_id, *args_log),
        )
        filas = cur.fetchall()
        ids_entrantes = [f["id"] for f in filas if f.get("plantilla_clave") == "respuesta"]
        etiquetas_por_id = {}
        if ids_entrantes:
            placeholders = ", ".join(["%s"] * len(ids_entrantes))
            cur.execute(
                f"SELECT log_envio_id, etiquetas, origen FROM respuesta_etiquetas"
                f" WHERE log_envio_id IN ({placeholders})", ids_entrantes,
            )
            for fila in cur.fetchall():
                try:
                    etiquetas = [
                        e for e in json.loads(fila["etiquetas"])
                        if e in ETIQUETAS_RESPUESTA
                    ]
                except (TypeError, ValueError):
                    etiquetas = []
                etiquetas_por_id[fila["log_envio_id"]] = {
                    "etiquetas": etiquetas,
                    "origen": "automatico" if fila.get("origen") == "automatico" else "manual",
                }
    pac["interesado"] = bool(pac.get("interesado"))
    pac["whatsapp_opt_out"] = bool(pac.get("whatsapp_opt_out"))
    mensajes = []
    for f in filas:
        entrante = (f.get("plantilla_clave") or "") == "respuesta"
        txt = (f.get("mensaje") or "").strip()
        etiqueta_info = (etiquetas_por_id.get(f["id"]) or {
            "etiquetas": list(etiquetas_automaticas(txt)), "origen": "automatico",
        }) if entrante else {"etiquetas": [], "origen": None}
        mensajes.append({
            "id": f["id"],
            "fecha": f["fecha_hora"].strftime("%d-%m-%Y %H:%M"),
            "direccion": "entrante" if entrante else "saliente",
            "texto": txt,
            "plantilla": None if entrante else (f.get("plantilla_clave") or None),
            "estado": f.get("estado_envio"),
            "emisor_id": f.get("wa_phone_id"),
            "error": f.get("descripcion_error"),
            "interes": entrante and es_mensaje_interes(txt),
            "etiquetas": etiqueta_info["etiquetas"],
            "origen_etiquetas": etiqueta_info["origen"],
        })
    ids_autorizados = list({f["whatsapp_message_id"] for f in filas
                          if f.get("plantilla_clave") == "respuesta" and f.get("whatsapp_message_id")})
    if ids_autorizados:
        with conectar() as conn, conn.cursor() as cur:
            marcas = ",".join(["%s"] * len(ids_autorizados))
            cur.execute("SELECT mensaje_id, recibido, audio_media_id, audio_transcripcion, wa_phone_id"
                        " FROM whatsapp_conversaciones_mensajes WHERE tipo='audio'"
                        f" AND telefono_paciente=%s AND BINARY mensaje_id IN ({marcas})"
                        " ORDER BY recibido LIMIT 500",
                        (normalizar_telefono(pac["telefono"]), *ids_autorizados))
            audios = cur.fetchall()
            ids_audio = {a["mensaje_id"] for a in audios}
            logs_audio = {f["id"] for f in filas if f.get("plantilla_clave") == "respuesta"
                          and f.get("whatsapp_message_id") in ids_audio}
            mensajes = [m for m in mensajes if m["id"] not in logs_audio]
            for audio in audios:
                mensajes.append(_presentar_audio(audio))
        mensajes.sort(key=lambda m: datetime.datetime.strptime(m["fecha"], "%d-%m-%Y %H:%M"))
    return {"paciente": pac, "mensajes": mensajes}


def _presentar_audio(fila):
    return {"id": fila["mensaje_id"], "texto": "[Audio recibido]", "tipo": "audio",
            "fecha": fila["recibido"].strftime("%d-%m-%Y %H:%M") if fila.get("recibido") else "01-01-1970 00:00",
            "direccion": "entrante", "etiquetas_editables": False,
            "emisor_id": fila.get("wa_phone_id"),
            "puede_transcribir": bool(fila.get("audio_media_id")),
            "transcripcion": fila.get("audio_transcripcion")}


class TranscribirAudioIn(BaseModel):
    mensaje_id: str = Field(..., min_length=1, max_length=255)


def transcribir_audio_paciente(paciente_id: int, body: TranscribirAudioIn,
                              ambiente: str = Query("produccion"), area_id: int | None = Query(None),
                              sesion: dict = Depends(sesion_actual)):
    datos = mensajes_paciente(paciente_id, ambiente=ambiente, area_id=area_id, sesion=sesion)
    return _transcribir_audio_visible(datos, body, sesion)


def _transcribir_audio_visible(datos, body, sesion):
    if not any(m.get("id") == body.mensaje_id and m.get("tipo") == "audio"
               for m in datos["mensajes"]):
        raise HTTPException(404, detail="Audio no encontrado en esta conversación.")
    return audio_transcripcion.transcribir(body.mensaje_id, sesion.get("usuario", ""))


def _call_center_numeros() -> list[str]:
    """Respaldo manual de números del call center (solo dígitos), en orden.
    Se usa solo si `call_center_url` no responde. Uno o varios, separados por
    coma, en la clave `call_center_numeros`."""
    crudo = config_get("call_center_numeros", "") or ""
    out = []
    for parte in crudo.split(","):
        n = re.sub(r"\D", "", parte)
        if n and n not in out:
            out.append(n)
    return out


def _numero_call_center_desde_url() -> str:
    """Pide un número al servicio configurado en `call_center_url`. Ese servicio
    devuelve un único número (solo dígitos, con código de país) y ya reparte la
    carga por su cuenta. Devuelve '' si no hay URL o la respuesta no sirve."""
    url = (config_get("call_center_url", "") or "").strip()
    if not url:
        return ""
    try:
        with httpx.Client(timeout=8, follow_redirects=True) as c:
            r = c.get(url)
        r.raise_for_status()
        n = re.sub(r"\D", "", r.text or "")
        # Un móvil chileno con código de país son 11 dígitos; damos margen.
        return n if 8 <= len(n) <= 15 else ""
    except Exception as e:
        log_error(f"_numero_call_center_desde_url({url})", e)
        return ""


def _contadores_call_center() -> dict:
    """{numero: nº de respuestas enviadas con ese número} según call_center_log
    (envíos con éxito). Como los números los entrega un servicio externo, se
    listan todos los que hayan aparecido en el registro."""
    usos = {}
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT numero_call_center AS n, COUNT(*) AS c FROM call_center_log"
                "  WHERE estado = 'enviado' GROUP BY numero_call_center ORDER BY c DESC, n"
            )
            for row in cur.fetchall():
                if row["n"]:
                    usos[row["n"]] = int(row["c"] or 0)
    except Exception as e:
        log_error("_contadores_call_center", e)
    return usos


def _elegir_numero_call_center() -> str:
    """Número del call center para la próxima respuesta. Primero se lo pide al
    servicio de `call_center_url` (que ya reparte la carga); si no responde, usa
    el respaldo manual `call_center_numeros` (el que menos se ha usado)."""
    n = _numero_call_center_desde_url()
    if n:
        return n
    nums = _call_center_numeros()
    if not nums:
        return ""
    if len(nums) == 1:
        return nums[0]
    usos = _contadores_call_center()
    minimo = min((usos.get(x, 0) for x in nums), default=0)
    return random.choice([x for x in nums if usos.get(x, 0) == minimo])


def _registrar_call_center_log(paciente_id, nombre, numero_paciente, numero_cc,
                               plantilla_clave, automatico, estado, error, base_datos,
                               vista_mensaje: dict | None = None) -> None:
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO call_center_log (paciente_id, nombre_paciente, numero_paciente,"
                " numero_call_center, plantilla_clave, automatico, estado, descripcion_error,"
                " base_datos, vista_mensaje)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (paciente_id, nombre, numero_paciente, numero_cc, plantilla_clave,
                 1 if automatico else 0, estado, (error or "")[:255] or None, base_datos,
                 json.dumps(vista_mensaje, ensure_ascii=False) if vista_mensaje else None),
            )
            conn.commit()
    except Exception as e:
        log_error("_registrar_call_center_log", e)


# Palabras que, si aparecen en la última plantilla enviada al paciente, hacen
# que el botón del call center autocomplete el mensaje de «oferta» en vez del
# genérico.
_CC_PALABRAS_OFERTA = re.compile(
    r"descuento|oferta|promoci[oó]n|precio\s+(?:especial|preferencial|rebajado)|"
    r"rebaja|liquidaci[oó]n|beca|arancel\s+especial|2\s*x\s*1|\d+\s*%|por\s+ciento|gratis|"
    r"sin\s+costo",
    re.IGNORECASE,
)


def _mensaje_boton_call_center(paciente_id, ambiente: str) -> str:
    """Texto que se autocompleta en el chat del call center cuando el paciente
    pulsa el botón. Depende de la última plantilla normal que se le envió: si
    mencionaba un descuento o un precio especial, usa el mensaje de «oferta»."""
    generico = (config_get("call_center_boton_mensaje", "") or "").strip()
    oferta = (config_get("call_center_boton_mensaje_oferta", "") or "").strip() or generico
    if not generico and not oferta:
        return ""
    if paciente_id is None:
        return generico
    try:
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT mensaje FROM log_envios WHERE paciente_id = %s"
                "  AND estado_envio = 'enviado'"
                "  AND COALESCE(plantilla_clave, '') NOT IN (%s, 'respuesta', 'ajuste_manual')"
                " ORDER BY id DESC LIMIT 1",
                (paciente_id, CALL_CENTER_CLAVE),
            )
            fila = cur.fetchone()
    except Exception as e:
        log_error(f"_mensaje_boton_call_center({paciente_id}, {ambiente})", e)
        return generico
    texto_origen = (fila or {}).get("mensaje") or ""
    return oferta if _CC_PALABRAS_OFERTA.search(texto_origen) else generico


def _mensaje_reagendar_de_plantilla(cita: dict) -> str:
    clave, centro = cita.get("plantilla_clave"), cita.get("centro_codigo")
    if not clave or not centro:
        return ""
    plantilla = next((p for p in leer_plantillas() if p.get("clave") == clave
                      and p.get("centro_codigo") == centro), None)
    return str((plantilla or {}).get("mensaje_preparado_reagendar") or "").strip()


paciente_reagendar.proveedor_mensaje_preparado = _mensaje_reagendar_de_plantilla


def _mensaje_crm_ultima_campania(telefono: str, emisor: dict | None, referencia: str | None = None) -> str | None:
    """Mensaje local de la última campaña aceptada para este teléfono y clínica."""
    phone_id = (emisor or {}).get("phoneNumberId")
    if not telefono or not phone_id:
        return None
    try:
        with conectar() as conn, conn.cursor() as cur:
            sql = ("SELECT plantilla_clave FROM log_envios WHERE numero_telefono=%s"
                   " AND wa_phone_id=%s AND envio_id IS NOT NULL AND estado_envio='enviado'")
            args = (telefono, phone_id)
            if referencia:
                sql += " AND BINARY whatsapp_message_id=BINARY %s"
                args += (referencia,)
            cur.execute(sql + " ORDER BY id DESC LIMIT 1", args)
            clave = (cur.fetchone() or {}).get("plantilla_clave")
        plantilla = next((p for p in leer_plantillas() if p.get("clave") == clave
                          and p.get("centro_codigo") == (emisor or {}).get("codigo")), None)
        return next((b.get("crm_mensaje") for b in (plantilla or {}).get("botones", [])
                     if b.get("accion") == "interes" and b.get("crm_mensaje")), None)
    except Exception as exc:
        log_error("call center: no se pudo recuperar el mensaje de la campaña", exc, solo_tipo=True)
        return None


def _contexto_prueba_interes(telefono: str, emisor: dict | None, referencia: str | None) -> dict | None:
    """Pruebas aceptadas en las últimas 24 h, acotadas al teléfono y emisor."""
    phone_id = (emisor or {}).get("phoneNumberId")
    if not phone_id:
        return None
    with conectar() as conn, conn.cursor() as cur:
        sql = ("SELECT mensaje_id, telefono, centro_codigo, plantilla_id, ambiente, nombre, apellido"
               " FROM call_center_prueba_envios WHERE telefono=%s AND wa_phone_id=%s"
               " AND centro_codigo=%s AND creado >= DATE_SUB(NOW(), INTERVAL 24 HOUR)")
        args = (telefono, phone_id, (emisor or {}).get("codigo"))
        if referencia:
            sql += " AND BINARY mensaje_id=BINARY %s"
            args += (referencia,)
        cur.execute(sql + " ORDER BY creado DESC LIMIT 1", args)
        return cur.fetchone()


def _guardar_contexto_prueba(message_id: str, telefono: str, emisor: dict,
                             plantilla: dict, ambiente: str, ejemplos: dict) -> None:
    if not message_id:
        raise ValueError("Meta no entregó identificador de la prueba")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM call_center_prueba_envios WHERE creado < DATE_SUB(NOW(), INTERVAL 48 HOUR)")
        cur.execute("INSERT INTO call_center_prueba_envios"
                    " (mensaje_id, telefono, wa_phone_id, centro_codigo, plantilla_id, ambiente, nombre, apellido)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                    (message_id, telefono, emisor["phoneNumberId"], emisor["codigo"], plantilla["id"], ambiente,
                     (ejemplos.get("nombre") or "")[:150], (ejemplos.get("apellido") or "")[:150]))
        conn.commit()


def _mensaje_preparado_callcenter(pac: dict, emisor: dict | None, consulta: str = "",
                                   referencia: str | None = None, mensaje_prueba: str | None = None) -> str:
    codigo = (emisor or {}).get("codigo")
    if consulta:
        return paciente_reagendar.mensaje_preparado_consulta(consulta, codigo)
    return (mensaje_prueba or _mensaje_crm_ultima_campania(
        normalizar_telefono(pac.get("telefono") or "") or "", emisor, referencia)
        or _respuesta_sistema("preparado_interes", codigo))


def _cc_datos_envio(pac: dict, ambiente: str, consulta: str = "",
                    emisor: dict | None = None, referencia: str | None = None,
                    mensaje_prueba: str | None = None, *,
                    mensaje_preparado: str | None = None) -> tuple[str, dict, str]:
    """Devuelve (texto renderizado, datos_plantilla, numero_asignado) para el
    mensaje fijo de call center. Añade el botón que abre el chat del call
    center si la clínica receptora tiene un número CRM válido. Nunca usa el
    número de otra clínica."""
    codigo = (emisor or {}).get("codigo")
    texto = _respuesta_sistema("consulta_callcenter" if consulta else "interes", codigo)
    texto = renderizar_mensaje(texto, pac)
    datos = {"texto": texto}
    numero = re.sub(r"\D", "", config_get(f"{codigo}_CRM_PHONE_NUMBER") or "") if codigo else ""
    if numero and not re.fullmatch(r"[1-9]\d{7,14}", numero):
        numero = ""
    if numero:
        url = f"https://wa.me/{numero}"
        mensaje_preparado = mensaje_preparado or _mensaje_preparado_callcenter(
            pac, emisor, consulta, referencia, mensaje_prueba)
        url += "?text=" + urllib.parse.quote(mensaje_preparado, safe="")
        datos["cta"] = {
            "texto": CALL_CENTER_PLANTILLA_FIJA["cc_boton_texto"][:20],
            "url": url,
        }
    return texto, datos, numero


def _emisor_para_respuesta(telefono: str, tabla: str | None = None) -> dict | None:
    """Emisor del webhook o del último envío al paciente, nunca el global."""
    actual = emisor_webhook_actual()
    if actual:
        vigente = resolver_phone_id(actual.get("phoneNumberId"))
        return vigente if vigente and vigente["configured"] else None
    try:
        with conectar() as conn, conn.cursor() as cur:
            sql = ("SELECT wa_phone_id FROM log_envios WHERE numero_telefono = %s"
                   " AND wa_phone_id IS NOT NULL")
            args = [telefono]
            if tabla:
                sql += " AND tabla_pacientes = %s"
                args.append(tabla)
            cur.execute(sql + " ORDER BY id DESC LIMIT 1", tuple(args))
            fila = cur.fetchone() or {}
        canal = resolver_phone_id(fila.get("wa_phone_id"))
        return canal if canal and canal["configured"] else None
    except Exception as exc:
        log_error("_emisor_para_respuesta", exc)
        return None


def _tabla_ultimo_envio_emisor(telefono: str, referencia: str | None = None) -> str | None:
    emisor = emisor_webhook_actual()
    if not emisor:
        return None
    try:
        with conectar() as conn, conn.cursor() as cur:
            sql = ("SELECT COALESCE(l.tabla_pacientes, e.base_datos) AS tabla_pacientes"
                   " FROM log_envios l JOIN envios e ON e.id = l.envio_id"
                   " WHERE l.wa_phone_id = %s AND l.numero_telefono = %s")
            args = (emisor["phoneNumberId"], telefono)
            if referencia:
                sql += " AND BINARY l.whatsapp_message_id=BINARY %s"
                args += (referencia,)
            cur.execute(sql + " ORDER BY l.id DESC LIMIT 1", args)
            return (cur.fetchone() or {}).get("tabla_pacientes")
    except Exception as exc:
        log_error("_tabla_ultimo_envio_emisor", exc)
        return None


def _despachar_call_center(pac: dict, ambiente: str, tabla: str | None = None,
                           consulta: str = "", texto_personalizado: str | None = None,
                           emisor_forzado: dict | None = None, automatico: bool = True,
                           referencia: str | None = None, mensaje_prueba: str | None = None,
                           mensaje_preparado: str | None = None, *,
                           categoria_consulta: str | None = None,
                           propagar_incierto: bool = False) -> dict:
    """Envía el mensaje fijo de call center a un paciente y lo registra en el
    historial y en call_center_log. Devuelve {ok, error, telefono}. No lanza.
    Con `tabla` (area) se etiqueta esa tabla y se salta el filtro de
    números autorizados de desarrollo."""
    telefono = normalizar_telefono((pac.get("telefono") or "").strip())
    if telefono is None:
        return {"ok": False, "error": "El teléfono del paciente no es válido", "telefono": None}
    if esta_suprimido(telefono):
        return {"ok": False, "error": "Número suprimido", "telefono": None}

    cfg = leer_config(ambiente)
    if tabla is None and entorno_valido(ambiente) == "desarrollo" and telefono not in set(cfg.get("numeros_autorizados", [])):
        return {"ok": False, "error": "El número no está autorizado en la base de desarrollo", "telefono": telefono}

    nombre = " ".join(x for x in [pac.get("nombre"), pac.get("apellido")] if x)
    emisor = emisor_forzado or _emisor_para_respuesta(telefono, tabla or tabla_pacientes(ambiente))
    if not emisor:
        return {"ok": False, "error": "No se pudo identificar el número emisor", "telefono": telefono}
    if categoria_consulta:
        codigo = emisor["codigo"]
        texto_personalizado = renderizar_mensaje(_respuesta_sistema(f"manual_{categoria_consulta}", codigo), pac)
        introduccion = _respuesta_sistema(f"preparado_{categoria_consulta}", codigo)
        introduccion = introduccion.replace("{clinica}", emisor["nombre"])
        mensaje_preparado = respuestas_manuales.preparar_texto(introduccion, consulta)
    texto, datos_plantilla, numero_cc = (
        _cc_datos_envio(pac, ambiente, consulta, emisor, mensaje_preparado=mensaje_preparado)
        if mensaje_preparado is not None else
        _cc_datos_envio(pac, ambiente, consulta, emisor, referencia, mensaje_prueba)
        if mensaje_prueba is not None else
        _cc_datos_envio(pac, ambiente, consulta, emisor, referencia)
        if referencia else _cc_datos_envio(pac, ambiente, consulta, emisor))
    if texto_personalizado is not None:
        texto = texto_personalizado.strip()
        datos_plantilla["texto"] = texto
    if not numero_cc:
        return {"ok": False, "error": f"{emisor['nombre']}: falta un número CRM válido", "telefono": telefono}
    if categoria_consulta and not respuestas_manuales.cabe_en_enlace(numero_cc, mensaje_preparado):
        return {"ok": False, "error": "El mensaje preparado supera el tamaño del enlace.", "telefono": telefono}
    esp_id = None
    if tabla is not None:
        _esp_cc = servicio_areas.area_por_tabla(tabla)
        esp_id = _esp_cc["id"] if _esp_cc else None

    canal = obtener_canal(cfg, (emisor or {}).get("phoneNumberId"))
    try:
        resultado = canal.enviar(telefono, texto, plantilla=datos_plantilla)
    except Exception as e:
        if propagar_incierto and isinstance(e, ResultadoEnvioIncierto):
            raise
        log_error(f"_despachar_call_center(pac={pac.get('id')}, {ambiente})", e)
        resultado = (False, None, f"Error inesperado: {e}")
    if len(resultado) == 3:
        ok, message_id, error = resultado
    else:
        ok, error = resultado
        message_id = None

    if esta_suprimido(telefono):
        return {"ok": False, "error": "Número suprimido", "telefono": None}

    registrar_historial(pac.get("id"), nombre, telefono, CALL_CENTER_CLAVE, texto,
                        "enviado" if ok else "error", error, ambiente=ambiente,
                        whatsapp_message_id=message_id,
                        area_id=esp_id, tabla_pacientes=tabla, emisor=emisor)
    if numero_cc:
        cta = datos_plantilla.get("cta") or {}
        vista = {"texto": texto, "boton_texto": cta.get("texto") or "",
                 "mensaje_preparado": urllib.parse.parse_qs(
                     urllib.parse.urlparse(cta.get("url") or "").query).get("text", [""])[0]}
        _registrar_call_center_log(
            pac.get("id"), nombre, telefono, numero_cc, CALL_CENTER_CLAVE,
            automatico, "enviado" if ok else "error", error, tabla or nombre_base(ambiente), vista,
        )
    return {"ok": ok, "error": error, "telefono": telefono,
            "numero_call_center": numero_cc, "message_id": message_id}


# Los pacientes reales agrupan intereses simultáneos por teléfono; las pruebas
# se separan por ID para permitir un aviso por cada mensaje nuevo.
_cc_auto_lock = threading.Lock()
_cc_auto_pendientes: set[str | tuple[str, str]] = set()


def _enviar_call_center_auto(tel: str, mensaje_prueba_id: str | None = None,
                             referencia: str | None = None) -> None:
    """Timer: envía el mensaje fijo de call center al paciente interesado cuyo
    número coincide, en la(s) base(s) donde esté marcado como interesado.

    Para pacientes reales se manda una vez por plantilla enviada: si el paciente
    responde interés a una plantilla nueva, se le manda el call center; si
    vuelve a escribir «me interesa» sin que haya una plantilla nueva de por
    medio, no se repite. Una baja y reintegración en cualquier momento lo
    vuelven elegible (si vuelve a estar `interesado`). En números de prueba,
    cada ID entrante de interés puede generar un aviso nuevo."""
    try:
        if esta_suprimido(tel):
            return
        prueba_por_mensaje = bool(mensaje_prueba_id and es_numero_prueba(tel))
        if prueba_por_mensaje:
            emisor_prueba = emisor_webhook_actual()
            try:
                contexto_prueba = _contexto_prueba_interes(tel, emisor_prueba, referencia) if emisor_prueba else None
            except Exception as exc:
                log_error("call center: no se pudo consultar el contexto de prueba", exc, solo_tipo=True)
                return
            if contexto_prueba:
                plantilla_prueba = next((p for p in leer_plantillas()
                    if p.get("id") == contexto_prueba["plantilla_id"]
                    and p.get("centro_codigo") == contexto_prueba["centro_codigo"]), None)
                if not plantilla_prueba:
                    log_error("call center: plantilla de prueba ya no disponible")
                    return
                preparado = next((b.get("crm_mensaje") for b in plantilla_prueba.get("botones") or []
                                  if b.get("accion") == "interes" and b.get("crm_mensaje")), "")
                paciente = {"id": None, "nombre": contexto_prueba.get("nombre") or "",
                            "apellido": contexto_prueba.get("apellido") or "", "telefono": tel}
                resultado = _despachar_call_center(paciente, contexto_prueba["ambiente"],
                    emisor_forzado=emisor_prueba, referencia=referencia, mensaje_prueba=preparado)
                if not resultado.get("ok"):
                    log_error("call center: no se pudo enviar la respuesta a la prueba")
                return
        # Una consulta reciente ya abrió el camino al número externo; no
        # intercalar el mensaje genérico mientras esa derivación esté vigente.
        if not prueba_por_mensaje:
            with conectar() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM call_center_derivaciones WHERE telefono = %s"
                    " AND estado IN ('pendiente','notificado')"
                    " AND creado >= NOW() - INTERVAL 24 HOUR LIMIT 1", (tel,))
                if cur.fetchone():
                    return
        match = "REPLACE(REPLACE(telefono, '+', ''), ' ', '') = REPLACE(REPLACE(%s, '+', ''), ' ', '')"
        # Bases legacy más cada tabla de area (Fase 2).
        objetivos = [("produccion", None), ("desarrollo", None)]
        for _e in servicio_areas.listar_tablas_areas():
            objetivos.append(("produccion", _e["nombre_tabla_base"]))
        tabla_origen = (_tabla_ultimo_envio_emisor(tel, referencia) if referencia
                        else _tabla_ultimo_envio_emisor(tel))
        if referencia and not tabla_origen:
            return  # No atribuir un clic a otra campaña o clínica.
        if tabla_origen:
            objetivos = [(amb, tabla) for amb, tabla in objetivos
                         if (tabla or tabla_pacientes(amb)) == tabla_origen]
        for amb, t_esp in objetivos:
            try:
                t = t_esp or tabla_pacientes(amb)
                if "interesado" not in columnas_tabla(t, amb):
                    continue
                with conectar(amb) as conn, conn.cursor() as cur:
                    cur.execute(f"SELECT * FROM {t} WHERE {match} AND interesado = 1 LIMIT 1", (tel,))
                    pac = cur.fetchone()
                    if not pac:
                        continue
                    # Un call center por cada plantilla REAL enviada (ronda).
                    # La exclusión es la lista canónica de plantillas "de
                    # sistema" (misma que usa _ultima_plantilla_ofertada): los
                    # marcadores que inserta el webhook (interes_boton,
                    # no_interes_boton, respuesta, bajas, avisos y ajustes)
                    # NO cuentan como plantilla, así que repetir interés en la
                    # misma ronda no re-dispara el envío.
                    cond_t, args_t = _cond_tabla_log(t)
                    cur.execute(
                        "SELECT"
                        "  (SELECT MAX(id) FROM log_envios WHERE paciente_id = %s"
                        f"     {cond_t}"
                        "     AND estado_envio = 'enviado'"
                        "     AND COALESCE(plantilla_clave, '') NOT IN"
                        "      ('respuesta', 'ajuste_manual', 'call_center', 'interes_boton',"
                        "       'no_interes_boton', 'baja_aviso', 'retractacion_aviso',"
                        "       'lista_opciones', 'lista_respuesta')"
                        "  ) AS ult_plantilla,"
                        "  (SELECT MAX(id) FROM log_envios WHERE paciente_id = %s"
                        f"     {cond_t}"
                        "     AND plantilla_clave = %s AND estado_envio = 'enviado') AS ult_cc",
                        (pac["id"], *args_t, pac["id"], *args_t, CALL_CENTER_CLAVE),
                    )
                    d = cur.fetchone() or {}
                    ult_plantilla, ult_cc = d.get("ult_plantilla"), d.get("ult_cc")
                    # Si ya se le mandó el call center después de la última
                    # plantilla, no hubo plantilla nueva en el medio: el interés
                    # repetido no se responde otra vez.
                    if not prueba_por_mensaje and ult_cc is not None and (
                            ult_plantilla is None or ult_cc > ult_plantilla):
                        continue
                res = (_despachar_call_center(pac, amb, tabla=t_esp, referencia=referencia)
                       if referencia else _despachar_call_center(pac, amb, tabla=t_esp))
                if res.get("ok"):
                    print("[CALL-CENTER auto] respuesta enviada", flush=True)
                    return  # Una sola respuesta por mensaje y centro, aunque esté en varias bases.
                else:
                    log_error(f"_enviar_call_center_auto({t}): {res.get('error')}")
            except Exception as e:
                log_error(f"_enviar_call_center_auto({t_esp or amb})", e)
    finally:
        with _cc_auto_lock:
            _cc_auto_pendientes.discard((tel, mensaje_prueba_id) if mensaje_prueba_id else tel)


CALL_CENTER_AUTO_SEGUNDOS = 1  # espera fija: siempre da tiempo a que quede feedback perceptible.


def _programar_call_center_auto(telefono: str, mensaje_id: str | None = None,
                                referencia: str | None = None) -> None:
    """Callback del webhook: programa el envío automático 1s después de
    detectar interés. Para números reales agrupa por teléfono; para pruebas
    reserva cada ID de Meta y evita repetir el mismo mensaje."""
    tel = normalizar_telefono(telefono) or telefono
    prueba = es_numero_prueba(tel)
    if prueba:
        if not mensaje_id:
            return  # Sin ID de Meta no se puede evitar el reenvío duplicado.
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT IGNORE INTO call_center_prueba_interes (mensaje_id, telefono)"
                " VALUES (%s, %s)", (mensaje_id[:255], tel),
            )
            reservado = cur.rowcount == 1
            conn.commit()
        if not reservado:
            return
    clave_pendiente = (tel, mensaje_id) if prueba else tel
    with _cc_auto_lock:
        if clave_pendiente in _cc_auto_pendientes:
            return
        _cc_auto_pendientes.add(clave_pendiente)
    contexto = contextvars.copy_context()
    timer = threading.Timer(CALL_CENTER_AUTO_SEGUNDOS, contexto.run,
                            args=((_enviar_call_center_auto, tel, mensaje_id if prueba else None, referencia)
                                  if referencia else (_enviar_call_center_auto, tel, mensaje_id if prueba else None)))
    timer.daemon = True
    timer.start()


# El webhook llama a este callback al detectar un mensaje de interés.
whatsapp_service.al_detectar_interes = _programar_call_center_auto


def _enviar_derivacion_consulta(derivacion_id: int) -> None:
    """Despacha una sola vez la invitación a conversar con el número externo."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT d.id, d.telefono, d.mensaje_original, d.base_datos, d.paciente_id, d.estado,"
                " d.motivos, d.wa_phone_id,"
                " EXISTS (SELECT 1 FROM whatsapp_conversaciones_mensajes m"
                " WHERE BINARY m.wa_phone_id=BINARY d.wa_phone_id"
                " AND BINARY m.telefono_paciente=BINARY d.telefono"
                " AND m.recibido>DATE_SUB(NOW(), INTERVAL 24 HOUR) AND m.recibido<=NOW()) AS ventana"
                " FROM call_center_derivaciones d WHERE d.id = %s", (derivacion_id,))
            d = cur.fetchone()
            if not d or d["estado"] != "pendiente" or esta_suprimido(d["telefono"]):
                return
            pacientes = WhatsAppService()._pacientes_con_tel(cur, d["telefono"])
            pac = next((p for p in pacientes if p["tabla"] == d["base_datos"]
                        and p["id"] == d["paciente_id"]), None)
            if not pac:
                cur.execute("UPDATE call_center_derivaciones SET estado = 'error' WHERE id = %s",
                            (derivacion_id,))
                conn.commit()
                return
        tabla = d["base_datos"]
        ambiente = "desarrollo" if tabla == tabla_pacientes("desarrollo") else "produccion"
        categoria = next(
            (respuestas_manuales.MOTIVOS_CATEGORIA[motivo] for motivo in (d.get("motivos") or "").split(",")
             if motivo in respuestas_manuales.MOTIVOS_CATEGORIA), None)
        emisor = resolver_phone_id(d["wa_phone_id"]) if d.get("wa_phone_id") else None
        if d.get("wa_phone_id") and (
            not emisor or not emisor.get("configured") or not d.get("ventana")
            or WhatsAppService(phone_number_id=d["wa_phone_id"])._estaba_opt_out(d["telefono"])
        ):
            res = {"ok": False, "error": "Emisor, ventana de atención o paciente no disponible."}
        else:
            res = _despachar_call_center(
                pac, ambiente, tabla=None if ambiente == "desarrollo" else tabla,
                consulta=d["mensaje_original"], emisor_forzado=emisor,
                categoria_consulta=categoria)
        if not res.get("ok"):
            log_error(f"derivación de call center #{derivacion_id}: no se pudo confirmar el aviso")
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE call_center_derivaciones SET estado = %s,"
                " numero_call_center = %s, aviso_id = %s WHERE id = %s AND estado = 'pendiente'",
                ("notificado" if res.get("ok") else "error",
                 res.get("numero_call_center"), res.get("message_id"), derivacion_id))
            conn.commit()
    except Exception as e:
        log_error("_enviar_derivacion_consulta", e)
        try:
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("UPDATE call_center_derivaciones SET estado = 'error'"
                            " WHERE id = %s AND estado = 'pendiente'", (derivacion_id,))
                conn.commit()
        except Exception as persist_error:
            log_error("_enviar_derivacion_consulta_estado", persist_error)


def _registrar_derivacion_consulta(telefono: str, texto: str, mensaje_id: str,
                                   motivos: tuple[str, ...], forzar_nueva: bool = False,
                                   tabla_preferida: str | None = None) -> str:
    """Deduplica por ID de Meta; solo números reales reutilizan consultas recientes."""
    if not mensaje_id or not motivos:
        return "sin_id"
    tel = normalizar_telefono(telefono) or telefono
    if esta_suprimido(tel):
        return "suprimida"
    # La cola CRM local no se utiliza. La consulta se gestiona mediante el
    # botón que abre el WhatsApp del CRM; no se copian respuestas a esa cola.
    emisor = emisor_webhook_actual()
    if motivos[0] in ("CONSULTA_CAMPANIA", "CONSULTA_DIRECTA"):
        catalogo = patrones_configurados(config_get("call_center_patrones_consulta", "{}"))
        motivo = respuestas_manuales.motivo_respuesta_automatica(texto, catalogo)
        motivos = (motivo, *motivos)
    nueva = False
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT derivacion_id FROM call_center_derivacion_mensajes"
                    " WHERE mensaje_id = %s", (mensaje_id,))
        if cur.fetchone():
            return "duplicada"
        if forzar_nueva or es_numero_prueba(tel):
            anterior = None  # Cada consulta nueva de prueba recibe su propio aviso.
        else:
            cur.execute(
                "SELECT id, estado FROM call_center_derivaciones"
                " WHERE telefono = %s AND estado IN ('pendiente','notificado','error')"
                " AND centro_codigo <=> %s"
                " AND creado >= NOW() - INTERVAL 30 MINUTE"
                " ORDER BY id DESC LIMIT 1 FOR UPDATE", (tel, (emisor or {}).get("codigo")))
            anterior = cur.fetchone()
        if anterior:
            derivacion_id = anterior["id"]
            if anterior["estado"] == "error":
                cur.execute("UPDATE call_center_derivaciones SET estado = 'pendiente'"
                            " WHERE id = %s", (derivacion_id,))
                nueva = True
        else:
            pacientes = WhatsAppService()._pacientes_con_tel(cur, tel)
            if emisor:
                pacientes = [p for p in pacientes
                             if p["tabla"] != reservo_pacientes.TABLA_LISTA_RESERVO
                             or mismo_centro(p.get("clinica_codigo"), emisor.get("codigo"))]
            if not pacientes:
                return "sin_paciente"
            tabla_origen = tabla_preferida or (_tabla_ultimo_envio_emisor(tel) if emisor else None)
            pac = next((p for p in pacientes if p["tabla"] == tabla_origen), None) or next((p for p in pacientes if p["tabla"] not in
                        (tabla_pacientes("desarrollo"), tabla_pacientes("produccion"))),
                       pacientes[-1])
            cur.execute(
                "INSERT INTO call_center_derivaciones"
                " (telefono, mensaje_original, motivos, base_datos, paciente_id, centro_codigo, wa_phone_id)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (tel, texto[:2000], ",".join(motivos), pac["tabla"], pac["id"],
                 (emisor or {}).get("codigo"), (emisor or {}).get("phoneNumberId")))
            derivacion_id = cur.lastrowid
            nueva = True
        cur.execute("INSERT INTO call_center_derivacion_mensajes"
                    " (mensaje_id, derivacion_id) VALUES (%s, %s)",
                    (mensaje_id[:255], derivacion_id))
        conn.commit()
    if nueva:
        contexto = contextvars.copy_context()
        timer = threading.Timer(0, contexto.run, args=(_enviar_derivacion_consulta, derivacion_id))
        timer.daemon = True
        timer.start()
    return "nueva" if nueva else "reutilizada"


_AVISO_CONSULTA_CAMPANIA = (
    "Por favor, para registrar tu consulta correctamente, escríbela completa en un solo mensaje. "
    "Después te enviaremos un botón para continuarla en el WhatsApp del call center."
)
_AVISO_CONSULTA_LARGA = (
    "¿Puedes resumir tu consulta en un solo mensaje? Así podremos prepararla "
    "para que la envíes a nuestro equipo por WhatsApp."
)


def _pide_detallar_consulta(texto: str) -> bool:
    """La frase explícita inicia la aclaración incluso sin campaña registrada."""
    return bool(re.search(r"\btengo\s+una\s+consulta\b", texto.casefold()))


def _ultima_campania_del_emisor(cur, telefono: str, phone_id: str,
                               referencia_meta_id: str | None) -> dict | None:
    """No atribuye una respuesta al reagendamiento ni a otro número emisor."""
    sql = (
        "SELECT l.id, COALESCE(l.tabla_pacientes, e.base_datos) AS base_datos"
        " FROM log_envios l JOIN envios e ON e.id=l.envio_id"
        " WHERE l.wa_phone_id=%s AND l.numero_telefono=%s"
        " AND l.estado_envio='enviado'"
    )
    if referencia_meta_id:
        cur.execute(sql + " AND l.whatsapp_message_id=%s ORDER BY l.id DESC LIMIT 1",
                    (phone_id, telefono, referencia_meta_id))
        exacta = cur.fetchone()
        if exacta:
            return None if exacta["base_datos"] == "paciente_reagendar" else exacta
    cur.execute(sql + " AND e.base_datos <> 'paciente_reagendar' ORDER BY l.id DESC LIMIT 1",
                (phone_id, telefono))
    ultima_normal = cur.fetchone()
    if not ultima_normal:
        return None
    # Un reagendamiento posterior desplaza a la campaña normal: sin referencia
    # explícita no se puede adjudicar con seguridad esa respuesta a la campaña.
    cur.execute(
        "SELECT l.id FROM log_envios l JOIN envios e ON e.id=l.envio_id"
        " WHERE l.wa_phone_id=%s AND l.numero_telefono=%s"
        " AND l.estado_envio='enviado' AND e.base_datos='paciente_reagendar'"
        " ORDER BY l.id DESC LIMIT 1", (phone_id, telefono))
    ultima_cita = cur.fetchone()
    return None if ultima_cita and ultima_cita["id"] > ultima_normal["id"] else ultima_normal


def _enviar_aviso_consulta_campania(telefono: str, phone_id: str,
                                    primer_mensaje_id: str, tabla: str | None) -> None:
    """Envía una sola pregunta; si falla, permite que el próximo mensaje reintente."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT estado, primer_mensaje_id FROM campania_consultas"
                " WHERE wa_phone_id=%s AND telefono=%s", (phone_id, telefono))
            estado = cur.fetchone() or {}
        if estado.get("estado") != "esperando" or estado.get("primer_mensaje_id") != primer_mensaje_id:
            return
        emisor = resolver_phone_id(phone_id)
        texto_aviso = _respuesta_sistema("consulta_detalle", emisor.get("codigo") if emisor else None)
        if _enviar_mensaje_directo(telefono, texto_aviso,
                                  "consulta_aclaracion", tabla_preferida=tabla):
            return
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM campania_consultas WHERE wa_phone_id=%s AND telefono=%s"
                        " AND primer_mensaje_id=%s AND estado='esperando'",
                        (phone_id, telefono, primer_mensaje_id))
            conn.commit()
    except Exception as exc:
        log_error("_enviar_aviso_consulta_campania", exc)


def _gestionar_consulta_campania(telefono: str, texto: str, mensaje_id: str,
                                 referencia_meta_id: str | None, *, decision_ventana: str | None = None) -> str:
    """Deriva una consulta concreta o pide que el paciente la envíe completa."""
    emisor = emisor_webhook_actual()
    if not emisor or not mensaje_id or not texto.strip():
        return "sin_campania"
    tel = normalizar_telefono(telefono) or telefono
    phone_id = emisor["phoneNumberId"]
    consulta_completa = (decision_ventana == "derivar" if decision_ventana
                         else es_pregunta_de_precio(texto))
    texto_largo = len(texto.strip()) > 500
    with conectar() as conn, conn.cursor() as cur:
        campania = _ultima_campania_del_emisor(cur, tel, phone_id, referencia_meta_id)
        cur.execute("SELECT campania_log_id, primer_mensaje_id, ultimo_mensaje_id,"
                    " estado, actualizado"
                    " FROM campania_consultas WHERE wa_phone_id=%s AND telefono=%s FOR UPDATE",
                    (phone_id, tel))
        estado = cur.fetchone() or {}
        vigente = (estado.get("actualizado") and
                   estado["actualizado"] >= datetime.datetime.now() - datetime.timedelta(days=7))
        if not campania:
            esperando_directa = (estado.get("campania_log_id") == 0 and vigente
                                 and estado.get("estado") == "esperando")
            if not decision_ventana and not esperando_directa and not _pide_detallar_consulta(texto):
                return "sin_campania"
            # Los envíos de prueba no crean lote en `envios`. Su último
            # contacto desde este emisor permite preferir la base correcta.
            cur.execute(
                "SELECT tabla_pacientes FROM log_envios WHERE wa_phone_id=%s"
                " AND numero_telefono=%s AND tabla_pacientes IS NOT NULL"
                " ORDER BY id DESC LIMIT 1", (phone_id, tel))
            campania = {"id": 0, "base_datos": (cur.fetchone() or {}).get("tabla_pacientes")}
        misma_campania = estado.get("campania_log_id") == campania["id"]
        if not decision_ventana and misma_campania and estado.get("estado") == "completada":
            nueva_prueba = (consulta_completa and mensaje_id[:255] != estado.get("ultimo_mensaje_id")
                            and es_numero_prueba(tel))
            if not nueva_prueba and (campania["id"] != 0 or not _pide_detallar_consulta(texto)):
                return "ya_gestionada"
        if decision_ventana != "aclarar" and misma_campania and vigente and estado.get("estado") == "esperando":
            if estado.get("primer_mensaje_id") == mensaje_id[:255]:
                return "esperando"
            if _pide_detallar_consulta(texto) and not consulta_completa:
                return "esperando"  # repetir la frase no es el detalle solicitado
            if texto_largo:
                if estado.get("ultimo_mensaje_id") == "consulta_larga_avisada":
                    return "texto_largo"
                cur.execute("UPDATE campania_consultas SET ultimo_mensaje_id='consulta_larga_avisada'"
                            " WHERE wa_phone_id=%s AND telefono=%s", (phone_id, tel))
                conn.commit()
                contexto = contextvars.copy_context()
                timer = threading.Timer(
                    0, contexto.run,
                    args=(_enviar_mensaje_directo, tel,
                          _respuesta_sistema("consulta_larga", emisor.get("codigo")),
                          "consulta_aclaracion"),
                    kwargs={"tabla_preferida": campania.get("base_datos")})
                timer.daemon = True
                timer.start()
                return "texto_largo"
            cur.execute("UPDATE campania_consultas SET estado='completada',"
                        " ultimo_mensaje_id=%s WHERE wa_phone_id=%s AND telefono=%s",
                        (mensaje_id[:255], phone_id, tel))
            conn.commit()
            derivar = True
        else:
            derivar = consulta_completa and not texto_largo
            ultimo = mensaje_id[:255] if derivar else None
            siguiente = "completada" if derivar else "esperando"
            cur.execute(
                "INSERT INTO campania_consultas"
                " (wa_phone_id, telefono, campania_log_id, primer_mensaje_id, ultimo_mensaje_id, estado)"
                " VALUES (%s, %s, %s, %s, %s, %s)"
                " ON DUPLICATE KEY UPDATE campania_log_id=VALUES(campania_log_id),"
                " primer_mensaje_id=VALUES(primer_mensaje_id), ultimo_mensaje_id=VALUES(ultimo_mensaje_id),"
                " estado=VALUES(estado), actualizado=NOW()",
                (phone_id, tel, campania["id"], mensaje_id[:255], ultimo, siguiente))
            conn.commit()
    if derivar:
        try:
            resultado = _registrar_derivacion_consulta(
                tel, texto, mensaje_id,
                ("CONSULTA_CAMPANIA" if campania["id"] else "CONSULTA_DIRECTA",), True,
                tabla_preferida=campania.get("base_datos"))
        except Exception:
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("UPDATE campania_consultas SET estado='esperando'"
                            " WHERE wa_phone_id=%s AND telefono=%s AND ultimo_mensaje_id=%s",
                            (phone_id, tel, mensaje_id[:255]))
                conn.commit()
            raise
        if resultado not in ("nueva", "duplicada"):
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("UPDATE campania_consultas SET estado='esperando'"
                            " WHERE wa_phone_id=%s AND telefono=%s AND ultimo_mensaje_id=%s",
                            (phone_id, tel, mensaje_id[:255]))
                conn.commit()
        return resultado
    contexto = contextvars.copy_context()
    timer = threading.Timer(
        0, contexto.run,
        args=(_enviar_aviso_consulta_campania, tel, phone_id, mensaje_id[:255],
              campania.get("base_datos")))
    timer.daemon = True
    timer.start()
    return "detalle_solicitado"


whatsapp_service.al_consulta_campania = _gestionar_consulta_campania


def _programar_consulta_entrante(telefono, texto, mensaje_id, referencia):
    emisor = emisor_webhook_actual()
    if not emisor or not mensaje_id:
        return "sin_campania"
    catalogo = patrones_configurados(config_get("call_center_patrones_consulta", "{}"))
    bots = patrones_bot_configurados(config_get("call_center_patrones_bot", "{}"))
    if not tipo_consulta_entrante(texto, catalogo, patrones_bot=bots):
        return "sin_consulta"
    programada = consultas_ventana.programar(
        emisor["phoneNumberId"], normalizar_telefono(telefono) or telefono, mensaje_id, referencia)
    return "programada" if programada else "no_programada"


whatsapp_service.al_programar_consulta = _programar_consulta_entrante


def _resolver_ventana_consulta(ventana):
    telefono = ventana["telefono"]
    emisor = resolver_phone_id(ventana["phone_id"])
    if not emisor or not emisor.get("configured") or esta_suprimido(telefono):
        return
    servicio = WhatsAppService(phone_number_id=emisor["phoneNumberId"])
    if servicio._estaba_opt_out(telefono):
        return
    catalogo = patrones_configurados(config_get("call_center_patrones_consulta", "{}"))
    bots = patrones_bot_configurados(config_get("call_center_patrones_bot", "{}"))
    mensajes = [m for m in ventana["mensajes"] if m["tipo"] != "text" or
                detectar_automatizacion(m["texto"] or "", bots)[0] == "SIN_EVIDENCIA_AUTOMATIZACION"]
    consultas = [(m, tipo_consulta_entrante(m["texto"] or "", catalogo, patrones_bot=bots))
                 for m in mensajes if m["tipo"] == "text"
                 and not whatsapp_service.es_solo_saludo_o_estado(m["texto"] or "")]
    elegida = next((m for m, tipo in consultas if tipo == "consulta"), None)
    decision = "derivar" if elegida and len(mensajes) == 1 else "aclarar"
    elegida = elegida or next((m for m, tipo in consultas if tipo == "aclarar"), None)
    if not elegida:
        return
    referencia = elegida["consulta_referencia"] or next(
        (m["consulta_referencia"] for m in mensajes if m["consulta_referencia"]), None)
    token = whatsapp_service.EMISOR_WEBHOOK.set(emisor)
    try:
        _gestionar_consulta_campania(
            telefono, elegida["texto"], elegida["mensaje_id"], referencia, decision_ventana=decision)
    finally:
        whatsapp_service.EMISOR_WEBHOOK.reset(token)


def _revisar_ventanas_consulta():
    for _ in range(25):
        ventana = consultas_ventana.tomar_ventana()
        if ventana is None:
            break
        if ventana:
            try:
                _resolver_ventana_consulta(ventana)
            except Exception as exc:
                log_error("procesar ventana de consulta", exc, solo_tipo=True)


async def _loop_ventanas_consulta():
    while True:
        try:
            await asyncio.to_thread(_revisar_ventanas_consulta)
        except Exception as exc:
            log_error("scheduler de ventanas de consulta", exc, solo_tipo=True)
        await asyncio.sleep(5)


def _contexto_derivacion_crm(cur, emisor: dict, telefono: str, mensaje_id: str,
                            tipo: str, timestamp: str | None,
                            referencia_meta_id: str | None) -> dict:
    """Instantánea acotada al paciente y número receptor, sin inferir campaña."""
    def fecha(valor):
        return valor.isoformat() if hasattr(valor, "isoformat") else str(valor or "")

    contexto = {
        "version": 1,
        "clinica": {"codigo": emisor["codigo"], "nombre": emisor["nombre"],
                     "phone_number_id": emisor["phoneNumberId"],
                     "numero_emisor": emisor["phoneNumber"]},
        "mensaje_actual": {"id": mensaje_id, "tipo": tipo, "texto": "", "timestamp_meta": timestamp},
        "campania": None,
        "historial": [],
    }
    if referencia_meta_id:
        cur.execute(
            "SELECT l.envio_id, l.plantilla_clave, l.mensaje, l.fecha_hora,"
            " e.plantilla_nombre, e.base_datos FROM log_envios l"
            " LEFT JOIN envios e ON e.id = l.envio_id"
            " WHERE l.whatsapp_message_id = %s AND l.numero_telefono = %s"
            " AND l.wa_phone_id = %s AND l.estado_envio = 'enviado' LIMIT 2",
            (referencia_meta_id, telefono, emisor["phoneNumberId"]),
        )
        coincidencias = cur.fetchall() or []
        if len(coincidencias) == 1:
            fila = coincidencias[0]
            contexto["campania"] = {
                "envio_id": fila.get("envio_id"), "nombre": fila.get("plantilla_nombre"),
                "plantilla": fila.get("plantilla_clave"), "base_datos": fila.get("base_datos"),
                "mensaje_original": fila.get("mensaje"), "fecha": fecha(fila.get("fecha_hora")),
                "whatsapp_message_id": referencia_meta_id,
            }
    cur.execute(
        "SELECT mensaje_id, tipo, texto, recibido FROM whatsapp_conversaciones_mensajes"
        " WHERE wa_phone_id = %s AND telefono_paciente = %s"
        " ORDER BY recibido DESC, mensaje_id DESC LIMIT 20",
        (emisor["phoneNumberId"], telefono),
    )
    entradas = [{"direccion": "entrante", "id": fila["mensaje_id"],
                 "tipo": fila["tipo"], "texto": fila.get("texto"),
                 "fecha": fecha(fila.get("recibido"))} for fila in (cur.fetchall() or [])]
    cur.execute(
        "SELECT whatsapp_message_id, mensaje, plantilla_clave, fecha_hora"
        " FROM log_envios WHERE wa_phone_id = %s AND numero_telefono = %s"
        " AND estado_envio = 'enviado'"
        " AND COALESCE(plantilla_clave, '') NOT IN ('respuesta', 'ajuste_manual')"
        " ORDER BY fecha_hora DESC, id DESC LIMIT 20",
        (emisor["phoneNumberId"], telefono),
    )
    salidas = [{"direccion": "saliente", "id": fila.get("whatsapp_message_id"),
                "tipo": fila.get("plantilla_clave"), "texto": fila.get("mensaje"),
                "fecha": fecha(fila.get("fecha_hora"))} for fila in (cur.fetchall() or [])]
    contexto["historial"] = sorted(entradas + salidas, key=lambda fila: fila["fecha"])[-20:]
    return contexto


def _encolar_derivacion_crm(telefono: str, texto: str, mensaje_id: str,
                           motivos: tuple[str, ...], *, tipo: str = "text",
                           timestamp: str | None = None,
                           referencia_meta_id: str | None = None) -> None:
    """Registra toda respuesta legítima; no envía datos fuera de SNW sin contrato CRM."""
    emisor = emisor_webhook_actual()
    if not emisor or not emisor.get("phoneNumberId") or not mensaje_id:
        return
    try:
        with conectar() as conn, conn.cursor() as cur:
            contexto = _contexto_derivacion_crm(
                cur, emisor, telefono, mensaje_id, tipo, timestamp, referencia_meta_id)
            contexto["mensaje_actual"]["texto"] = texto[:2000]
            if "BAJA" in motivos:
                # El CRM futuro solo necesita el evento de baja, no copiar el
                # historial clínico/comercial junto a una oposición.
                contexto["historial"] = []
                contexto["campania"] = None
            cur.execute(
                "INSERT IGNORE INTO crm_derivaciones_pendientes"
                " (mensaje_id, telefono, mensaje, motivos, centro_codigo, wa_phone_id, numero_emisor, contexto_json)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (mensaje_id[:255], telefono, texto[:2000], ",".join(motivos),
                 emisor["codigo"], emisor["phoneNumberId"], emisor["phoneNumber"],
                 json.dumps(contexto, ensure_ascii=False)),
            )
            conn.commit()
    except Exception as exc:
        log_error("_encolar_derivacion_crm", exc)


whatsapp_service.al_detectar_consulta = _registrar_derivacion_consulta
# Decisión vigente: no producir nuevas entradas en crm_derivaciones_pendientes.
# Se conserva la tabla histórica sin eliminar registros existentes.
whatsapp_service.al_derivar_crm = None


def _enviar_respuesta_reagendar(evento: dict) -> None:
    """Respuesta de servicio al paciente; el contacto con CRM lo inicia él."""
    cita = evento["cita"]
    accion = evento["accion"]
    mensaje_id = evento["mensaje_id"]
    telefono = cita["paciente_telefono_normalizado"]
    try:
        if esta_suprimido(telefono):
            paciente_reagendar.marcar_respuesta_reagendar(mensaje_id, None, "OMITIDO")
            return
        cfg = config_all(refresh=True)
        canal = resolver_phone_id(cita["whatsapp_phone_number_id"], cfg)
        if not canal or not canal["configured"] or canal["codigo"] != cita["centro_codigo"]:
            raise ValueError("Emisor de la cita no disponible")
        if cfg.get("metodo_envio") != "api_oficial":
            raise ValueError("Motor oficial no disponible")
        if cfg.get("entorno") == "desarrollo" and not es_numero_prueba(telefono):
            raise ValueError("Destinatario no autorizado para desarrollo")
        if accion == "SOLICITAR_CONSULTA":
            texto = _respuesta_sistema("reagendar_consulta", canal["codigo"])
            extra = None
        else:
            if accion == "REAGENDAR":
                preparado = (evento.get("mensaje_preparado")
                             or paciente_reagendar.mensaje_preparado_reagendar(cita))
            else:
                preparado = (evento.get("mensaje_preparado")
                             or paciente_reagendar.mensaje_preparado_consulta(evento["texto"], canal["codigo"]))
            numero = re.sub(r"\D", "", cfg.get(f"{canal['codigo']}_CRM_PHONE_NUMBER") or "")
            if not re.fullmatch(r"[1-9]\d{7,14}", numero):
                raise ValueError("Número CRM de la clínica no disponible")
            url = f"https://wa.me/{numero}?text={urllib.parse.quote(preparado, safe='')}"
            tipo_respuesta = ("reagendar_derivacion" if accion == "REAGENDAR"
                              else "consulta_reagendar_derivacion")
            texto = _respuesta_sistema(tipo_respuesta, canal["codigo"])
            extra = {"cta": {"texto": "Ir a call center", "url": url}}
        ok, respuesta_id, _error, _ = asyncio.run(
            WhatsAppService(phone_number_id=canal["phoneNumberId"]).enviar(
                telefono, texto, plantilla=extra))
        registrar_historial(None, cita.get("paciente_nombre") or "", telefono,
                            "reagendar_respuesta", texto, "enviado" if ok else "error", _error,
                            ambiente="produccion", whatsapp_message_id=respuesta_id,
                            tabla_pacientes="paciente_reagendar", emisor=canal)
        paciente_reagendar.marcar_respuesta_reagendar(
            mensaje_id, respuesta_id, "ENVIADO" if ok else "ERROR")
    except Exception as exc:
        # No registrar el texto, URL ni detalle de la excepción: pueden incluir PII.
        log_error(f"respuesta de reagendamiento: {type(exc).__name__}")
        paciente_reagendar.marcar_respuesta_reagendar(mensaje_id, None, "ERROR")


def _registrar_respuesta_reagendar(telefono: str, texto: str, mensaje_id: str,
                                   referencia_id: str | None,
                                   declina: str | None,
                                   consulta: bool | None = None) -> str | None:
    emisor = emisor_webhook_actual()
    if not emisor:
        return None
    evento = paciente_reagendar.registrar_respuesta_reagendar(
        telefono, emisor["phoneNumberId"], mensaje_id, referencia_id, texto,
        declina=declina, consulta=consulta)
    if not evento:
        return None
    if evento["accion"] in ("DUPLICADO", "CONTACTO_YA_OFRECIDO"):
        return "gestionado"
    if evento["accion"] in ("BAJA", "DESINTERES"):
        paciente_reagendar.marcar_respuesta_reagendar(mensaje_id, None, "OMITIDO")
        return "declinado"
    if evento["accion"] == "REACTIVADO":
        return "gestionado"
    if evento["accion"] == "RESPUESTA":
        paciente_reagendar.marcar_respuesta_reagendar(mensaje_id, None, "OMITIDO")
        return "gestionado"
    threading.Thread(target=_enviar_respuesta_reagendar, args=(evento,), daemon=True).start()
    return "gestionado"


whatsapp_service.al_respuesta_reagendar = _registrar_respuesta_reagendar


_MENSAJE_BAJA_DESPEDIDA = (
    "Lamentamos que te vayas. Ya no recibirás notificaciones. Si quieres "
    "eliminar tus datos de este sistema y bloquear tu número para futuros "
    "envíos, escribe ELIMINAR. Si quieres reincorporarte, responde con "
    "cualquier otro mensaje que no sea otra baja. La eliminación es permanente aquí y no borra "
    "los datos del sistema de origen."
)
_MENSAJE_BAJA_PRUEBA = (
    "Lamentamos que te vayas. Ya no recibirás notificaciones. Este es un "
    "número de prueba: escribe ELIMINAR para simular la eliminación, sin "
    "borrar tus datos ni bloquear tu número. Si quieres reincorporarte, "
    "responde con cualquier otro mensaje que no sea otra baja."
)
_MENSAJE_BIENVENIDA_DEVUELTA = (
    "¡Bienvenido/a de vuelta! Ya reactivamos tus notificaciones."
    " Puedes volver a darte de baja cuando quieras."
)
_MENSAJE_OPCIONES_INSULTO = (
    "Lamentamos que hayas tenido una mala experiencia. Si quieres, puedes "
    "hablar con callcenter o darte de baja inmediatamente."
)

# Textos visibles al paciente. Cada clínica puede sobrescribirlos en la tabla
# configuracion; sin valor propio se usa el texto vigente de SNW.
_RESPUESTAS_SISTEMA = {
    "preparado_interes": ("Mensaje preparado · interés", "Hola, estoy interesado/a en la oferta que me enviaron.",
                            "Se abre en el chat del call center; una plantilla puede definir otro texto.") ,
    "preparado_consulta": ("Mensaje preparado · consulta", paciente_reagendar.MENSAJE_PREPARADO_CONSULTA,
                            "Incluye {consulta} para incorporar la consulta escrita por el paciente."),
    "preparado_reagendar": ("Mensaje preparado · reagendamiento", paciente_reagendar.MENSAJE_PREPARADO_REAGENDAR,
                             "Incluye {paciente_nombre}, {doctor_nombre} y {clinica_nombre}."),
    "interes": ("Interés · botón de call center", CALL_CENTER_TEXTO_DEFAULT,
                "Se envía cuando el paciente indica interés en una campaña."),
    "consulta_callcenter": ("Consulta · botón de call center", "",
                            "Se envía después de registrar una consulta de campaña."),
    "consulta_detalle": ("Consulta · pedir detalle", _AVISO_CONSULTA_CAMPANIA,
                         "Pide la consulta completa en un solo mensaje."),
    "consulta_larga": ("Consulta · pedir un resumen", _AVISO_CONSULTA_LARGA,
                       "Se envía si la consulta supera el máximo admitido."),
    **{
        f"{prefijo}_{codigo}": (f"{titulo} · {respuesta.etiqueta}", texto, ayuda)
        for codigo, respuesta in respuestas_manuales.CATEGORIAS.items()
        for prefijo, titulo, texto, ayuda in (
            ("manual", "Aviso al paciente", respuesta.aviso,
             "Acompaña al botón enviado desde Historial."),
            ("preparado", "Chat de call center", respuesta.introduccion,
             "Puedes usar {clinica}. El mensaje original se agrega al final."),
        )
    },
    "reagendar_consulta": ("Reagendamiento · pedir consulta",
                           "Escríbenos tu consulta para prepararla y abrir el WhatsApp "
                           "del equipo de atención de tu clínica.",
                           "Se envía si el paciente pide hacer una consulta sobre su reagendamiento."),
    "reagendar_derivacion": ("Reagendamiento · abrir nuevo chat",
                             "Si quieres continuar con tu reagendamiento, toca «Ir a call center». "
                             "Se abrirá un nuevo chat con un mensaje preparado para que puedas "
                             "enviarlo al equipo. 💚",
                             "Acompaña al botón que abre el chat del CRM para reagendar."),
    "consulta_reagendar_derivacion": ("Consulta de reagendamiento · abrir nuevo chat",
                                      "Si quieres continuar con tu consulta, toca «Ir a call center». "
                                      "Se abrirá un nuevo chat con un mensaje preparado para que puedas "
                                      "enviarlo al equipo. 💚",
                                      "Acompaña al botón del CRM tras una consulta de reagendamiento."),
    "baja": ("Baja · pacientes", _MENSAJE_BAJA_DESPEDIDA,
             "Debe explicar ELIMINAR, la eliminación permanente aquí, el sistema de origen y cómo reincorporarse."),
    "baja_prueba": ("Baja · números de prueba", _MENSAJE_BAJA_PRUEBA,
                    "Debe aclarar que ELIMINAR solo simula el borrado en números de prueba."),
    "reincorporacion": ("Reincorporación", _MENSAJE_BIENVENIDA_DEVUELTA,
                        "Se envía cuando el paciente vuelve a activar sus notificaciones."),
    "mala_experiencia": ("Mala experiencia · opciones", _MENSAJE_OPCIONES_INSULTO,
                         "Acompaña las opciones para hablar con call center o darse de baja."),
}


def _clave_respuesta_sistema(codigo: str, tipo: str) -> str:
    return f"respuesta_sistema_{codigo}_{tipo}"


def _respuesta_sistema(tipo: str, codigo: str | None = None,
                       cfg: dict | None = None) -> str:
    obtener = cfg.get if cfg is not None else config_get
    valor = obtener(_clave_respuesta_sistema(codigo, tipo)) if codigo else ""
    if valor and valor.strip():
        return valor.strip()
    if tipo == "consulta_callcenter":
        base = (obtener("call_center_aviso_consulta") or CALL_CENTER_TEXTO_DEFAULT).strip()
        if "tal como" not in base.casefold():
            base += " Tu consulta quedó registrada. Envía el mensaje preparado tal como está para continuar."
        return base
    return _RESPUESTAS_SISTEMA[tipo][1]


def _codigo_respuesta_telefono(telefono: str) -> str | None:
    emisor = emisor_webhook_actual() or _emisor_para_respuesta(telefono)
    return emisor.get("codigo") if emisor else None


def _reservar_aviso_unico(telefono: str, tipo: str) -> bool:
    """Reserva un aviso automático para que solo se envíe una vez por teléfono."""
    tel = normalizar_telefono(telefono) or telefono
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT IGNORE INTO whatsapp_avisos_unicos (telefono, tipo) VALUES (%s, %s)",
                (tel, tipo),
            )
            conn.commit()
            return cur.rowcount == 1
    except Exception as e:
        log_error(f"_reservar_aviso_unico({tipo})", e)
        return False


def _reservar_aviso_insulto(telefono: str) -> bool:
    """Un aviso como máximo cada 24 h por número, también entre instancias."""
    tel = normalizar_telefono(telefono) or telefono
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT IGNORE INTO whatsapp_avisos_unicos (telefono, tipo)"
                " VALUES (%s, 'insulto_baja')", (tel,),
            )
            reservado = cur.rowcount == 1
            if not reservado:
                cur.execute(
                    "UPDATE whatsapp_avisos_unicos SET enviado = NOW()"
                    " WHERE telefono = %s AND tipo = 'insulto_baja'"
                    " AND enviado < DATE_SUB(NOW(), INTERVAL 24 HOUR)", (tel,),
                )
                reservado = cur.rowcount == 1
            conn.commit()
            return reservado
    except Exception as exc:
        log_error("reservar aviso de opciones de baja", exc)
        return False


def _enviar_mensaje_directo(telefono_evento: str, texto: str, clave_log: str,
                           plantilla: dict | None = None,
                           tabla_preferida: str | None = None) -> bool:
    """Manda un mensaje de texto libre (respuesta inmediata, dentro de la
    ventana de 24h) al paciente que coincide con este teléfono. Se usa para
    los avisos automáticos de baja y retractación: no dependen de un template
    aprobado por Meta porque son respuesta inmediata a un mensaje del propio
    paciente.

    El mensaje sale UNA sola vez: se busca en producción y, si el paciente
    existe ahí, es el único envío. Desarrollo solo se usa como respaldo
    cuando el paciente no está en producción."""
    tel = normalizar_telefono(telefono_evento) or telefono_evento
    if esta_suprimido(tel):
        return False
    if config_get("entorno", "desarrollo").strip().lower() == "desarrollo":
        if tel not in _numeros_prueba_editables("desarrollo"):
            return False
    match = (
        "REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(telefono, '+', ''), ' ', ''),"
        " '-', ''), '(', ''), ')', ''), '.', '') = "
        "REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(%s, '+', ''), ' ', ''),"
        " '-', ''), '(', ''), ')', ''), '.', '')"
    )
    if config_get("entorno", "desarrollo").strip().lower() == "desarrollo":
        objetivos = [("desarrollo", tabla_pacientes("desarrollo"), None)]
    else:
        objetivos = [("produccion", tabla_pacientes("produccion"), None)]
        objetivos += [("produccion", a["nombre_tabla_base"], a["id"])
                      for a in servicio_areas.listar_tablas_areas()]
        objetivos.append(("produccion", reservo_pacientes.TABLA_LISTA_RESERVO, None))
        objetivos.append(("desarrollo", tabla_pacientes("desarrollo"), None))
    if tabla_preferida:
        objetivos.sort(key=lambda objetivo: objetivo[1] != tabla_preferida)
    for amb, t, area_id in objetivos:
        try:
            with conectar(amb) as conn, conn.cursor() as cur:
                if t == reservo_pacientes.TABLA_LISTA_RESERVO:
                    emisor_actual = emisor_webhook_actual()
                    cur.execute(
                        "SELECT p.*, b.clinica_codigo FROM reservo_lista_pacientes p"
                        " JOIN reservo_bases_contacto b ON b.id=p.lista_id"
                        f" WHERE {match.replace('telefono,', 'p.telefono,')} ORDER BY p.id DESC", (tel,))
                    pac = next((p for p in cur.fetchall()
                                if emisor_actual and mismo_centro(
                                    p.get("clinica_codigo"), emisor_actual.get("codigo"))), None)
                else:
                    cur.execute(f"SELECT * FROM {t} WHERE {match} LIMIT 1", (tel,))
                    pac = cur.fetchone()
            if not pac:
                continue
            cfg = leer_config(amb)
            if entorno_valido(amb) == "desarrollo" and tel not in set(cfg.get("numeros_autorizados", [])):
                continue
            nombre = " ".join(x for x in [pac.get("nombre"), pac.get("apellido")] if x)
            emisor = _emisor_para_respuesta(tel, t)
            if cfg.get("metodo_envio") == "api_oficial" and not emisor:
                return False
            canal = obtener_canal(cfg, (emisor or {}).get("phoneNumberId"))
            try:
                opciones_envio = {"permitir_aviso_baja": clave_log == "baja_aviso"}
                resultado = (canal.enviar(tel, texto, plantilla=plantilla, **opciones_envio) if plantilla
                             else canal.enviar(tel, texto, **opciones_envio))
            except Exception as e:
                log_error(f"_enviar_mensaje_directo(pac={pac.get('id')}, {amb})", e)
                resultado = (False, None, f"Error inesperado: {e}")
            if len(resultado) == 3:
                ok, message_id, error = resultado
            else:
                ok, error = resultado
                message_id = None
            if esta_suprimido(tel):
                return False
            registrar_historial(pac.get("id"), nombre, tel, clave_log, texto,
                                "enviado" if ok else "error", error, ambiente=amb,
                                whatsapp_message_id=message_id,
                                area_id=area_id, tabla_pacientes=t, emisor=emisor)
            return bool(ok and canal.nombre == "api_oficial")
        except Exception as e:
            log_error(f"_enviar_mensaje_directo({amb}, {t})", e)
    return False


def _avisar_baja(telefono: str) -> None:
    if esta_suprimido(telefono) or eliminacion_simulada_activa(telefono):
        return
    prueba = es_numero_prueba(telefono) or es_exento(telefono)
    if not prueba and oferta_eliminacion_enviada(telefono):
        return
    tipo_aviso = "baja_prueba" if prueba else "baja_eliminar"
    if not _reservar_aviso_unico(telefono, tipo_aviso):
        return
    codigo = _codigo_respuesta_telefono(telefono)
    mensaje = _respuesta_sistema("baja_prueba" if prueba else "baja", codigo)
    if _enviar_mensaje_directo(telefono, mensaje, "baja_aviso"):
        if not prueba:
            _reservar_aviso_unico(telefono, "eliminacion_ofrecida")
    else:
        tel = normalizar_telefono(telefono) or telefono
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_avisos_unicos"
                        " WHERE telefono = %s AND tipo = %s", (tel, tipo_aviso))
            conn.commit()


def _avisar_retractacion(telefono: str) -> None:
    if esta_suprimido(telefono) or eliminacion_simulada_activa(telefono):
        return
    if _reservar_aviso_unico(telefono, "reintegro"):
        _enviar_mensaje_directo(telefono,
                               _respuesta_sistema("reincorporacion", _codigo_respuesta_telefono(telefono)),
                               "retractacion_aviso")


def _avisar_insulto(telefono: str) -> None:
    """Ofrece elegir, sin modificar preferencias ni iniciar una derivación."""
    tel = normalizar_telefono(telefono) or telefono
    if (esta_suprimido(tel) or eliminacion_simulada_activa(tel)
            or WhatsAppService()._estaba_opt_out(tel)):
        return
    if not _reservar_aviso_insulto(tel):
        return
    if not _enviar_mensaje_directo(
            tel, _respuesta_sistema("mala_experiencia", _codigo_respuesta_telefono(tel)),
            "insulto_aviso",
            plantilla={"opciones_insulto": True}):
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_avisos_unicos"
                        " WHERE telefono = %s AND tipo = 'insulto_baja'", (tel,))
            conn.commit()


def _programar_aviso(fn, telefono: str) -> None:
    """El webhook (endpoint async) llama a estos callbacks de forma síncrona,
    dentro del event loop en curso; MotorApiOficial.enviar usa asyncio.run()
    por dentro, que no se puede anidar en un loop ya corriendo. Igual que el
    auto-envío de call center (_programar_call_center_auto), se despacha en
    un hilo aparte para salir del event loop."""
    contexto = contextvars.copy_context()
    timer = threading.Timer(0, contexto.run, args=(fn, telefono))
    timer.daemon = True
    timer.start()


# El webhook llama a estos callbacks al detectar una baja (por botón o texto
# libre) y al detectar que un paciente dado de baja volvió a escribir.
whatsapp_service.al_detectar_baja = lambda tel: _programar_aviso(_avisar_baja, tel)
whatsapp_service.al_detectar_retractacion = lambda tel: _programar_aviso(_avisar_retractacion, tel)
whatsapp_service.al_detectar_insulto = lambda tel, _mensaje_id: _programar_aviso(_avisar_insulto, tel)


def _servicio_plantilla(plantilla: dict) -> WhatsAppService:
    """Selecciona la WABA de la clínica sin recurrir a una cuenta global."""
    codigo = plantilla.get("centro_codigo")
    if not codigo:
        return WhatsAppService(phone_number_id="sin_clinica")
    try:
        canal = resolver_centro(codigo)
    except ValueError:
        return WhatsAppService(phone_number_id="inactivo")
    return WhatsAppService(phone_number_id=canal.get("phoneNumberId") or "incompleto")

def _reservar_interaccion_lista(mensaje_id: str | None) -> bool:
    """Evita respuestas duplicadas ante reintentos del webhook, también entre procesos."""
    if not mensaje_id:
        return False
    clave = hashlib.sha256(mensaje_id.encode("utf-8")).hexdigest()
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM whatsapp_interacciones_lista"
                        " WHERE creado < DATE_SUB(NOW(), INTERVAL 30 DAY)")
            cur.execute("INSERT IGNORE INTO whatsapp_interacciones_lista (mensaje_hash)"
                        " VALUES (%s)", (clave,))
            reservado = cur.rowcount == 1
            conn.commit()
        return reservado
    except Exception as exc:
        log_error("reservar interacción de lista", exc)
        return False


def _boton_de_lista(plantilla_id: int) -> dict | None:
    plantilla = next((p for p in leer_plantillas() if p.get("id") == plantilla_id), None)
    if (not plantilla or plantilla.get("whatsapp_template_status") != "APPROVED"
            or _aprobacion_plantilla(plantilla) != "aprobada"):
        return None
    vista = presentar_plantilla(plantilla)
    if vista["errores"]:
        return None
    return next((b for b in vista["botones"] if b.get("accion") == "opciones"), None)


def _enviar_lista_opciones(telefono: str, plantilla_id: int, mensaje_id: str | None) -> None:
    if config_get("metodo_envio") != "api_oficial" or esta_suprimido(telefono):
        return
    boton = _boton_de_lista(plantilla_id)
    if not boton or not _reservar_interaccion_lista(mensaje_id):
        return
    _enviar_mensaje_directo(
        telefono, "Selecciona una opción para recibir más información.", "lista_opciones",
        plantilla={"lista_opciones": {"plantilla_id": plantilla_id, "boton": boton}},
    )


def _responder_opcion_lista(telefono: str, plantilla_id: int, version: str,
                           indice: int, mensaje_id: str | None) -> None:
    if config_get("metodo_envio") != "api_oficial" or esta_suprimido(telefono):
        return
    boton = _boton_de_lista(plantilla_id)
    if not boton or version_opciones(boton["opciones"]) != version:
        return  # No responder con contenido distinto al de la lista recibida.
    opciones = boton["opciones"]
    if indice < 0 or indice >= len(opciones) or not _reservar_interaccion_lista(mensaje_id):
        return
    _enviar_mensaje_directo(telefono, opciones[indice]["mensaje"], "lista_respuesta")


whatsapp_service.al_mostrar_opciones = lambda tel, plantilla_id, msg_id: _programar_aviso(
    lambda t: _enviar_lista_opciones(t, plantilla_id, msg_id), tel)
whatsapp_service.al_responder_opcion = lambda tel, plantilla_id, version, indice, msg_id: _programar_aviso(
    lambda t: _responder_opcion_lista(t, plantilla_id, version, indice, msg_id), tel)


def _registrar_template_meta(p: dict, nombre_anterior: str | None = None,
                             lang_anterior: str | None = None,
                             template_id_anterior: str | None = None) -> dict:
    """Registra la plantilla en Meta: la CREA si es nueva, o la EDITA si ya
    existía con el mismo nombre+idioma. Devuelve la plantilla actualizada con
    los datos de Meta (template_id, status, error).

    'nombre_anterior'/'lang_anterior'/'template_id_anterior' deben ser los
    valores que tenía la plantilla ANTES de aplicar los cambios del usuario;
    así se detecta si el template de Meta sigue siendo el mismo (edición) o
    si cambió a otro nombre/idioma distinto (lo que requiere crear uno nuevo).

    No rompe el flujo si Meta falla: el error queda guardado en la plantilla."""
    nombre_template = (p.get("whatsapp_template") or "").strip() or slug(p.get("nombre", ""))
    lang = (p.get("whatsapp_template_lang") or "").strip() or "es"
    categoria = (p.get("whatsapp_template_categoria") or "").strip()

    p["whatsapp_template"] = nombre_template
    p["whatsapp_template_lang"] = lang
    p["whatsapp_template_categoria"] = categoria

    # Salvaguarda: los endpoints de crear/editar ya exigen categoría, pero si
    # llegara sin ella no se intenta registrar en Meta.
    if not categoria:
        p["whatsapp_template_id"] = None
        p["whatsapp_template_status"] = None
        p["whatsapp_template_error"] = None
        return p

    # Solo reutilizamos el template_id conocido si el nombre y el idioma no
    # cambiaron; si cambiaron, es un template distinto y hay que crearlo.
    id_conocido = (
        template_id_anterior
        if nombre_anterior == nombre_template and lang_anterior == lang
        else None
    )

    try:
        servicio = _servicio_plantilla(p)
        resultado = servicio.guardar_template_meta(
            nombre_template, p.get("texto", ""), lang, categoria,
            template_id_conocido=id_conocido,
            media_id=p.get("encabezado_media_id"),
            encabezado_texto=p.get("encabezado_texto"),
            pie_texto=p.get("pie_texto"),
            botones=p.get("botones"),
        )
    except Exception as e:
        log_error(f"_registrar_template_meta({nombre_template!r})", e)
        resultado = {"ok": False, "template_id": id_conocido, "status": None, "error": str(e)}

    p["whatsapp_template_id"] = resultado.get("template_id") or id_conocido
    p["whatsapp_template_status"] = resultado.get("status")
    p["whatsapp_template_error"] = resultado.get("error")
    p["encabezado_meta_registrado"] = bool(resultado.get("ok")) if p.get("encabezado_media_id") else None
    if resultado.get("ok"):
        # Los botones configurados forman parte de la versión enviada a Meta.
        p["botones"] = presentar_plantilla(p)["botones"]
        p["whatsapp_header_format"] = (obtener_media(p["encabezado_media_id"])["formato_meta"]
                                         if p.get("encabezado_media_id") else
                                         "TEXT" if p.get("encabezado_texto") else None)
    # Crear o reenviar a revisión nunca deja la plantilla en APPROVED de
    # entrada (Meta siempre la vuelve a revisar); se limpia el aviso de
    # «aprobada recientemente» de una aprobación previa si la hubo.
    if resultado.get("status") != "APPROVED":
        p["whatsapp_template_aprobada_en"] = None
    return p


def _plantillas_visibles(sesion: dict, plantillas: list) -> list:
    """Subconjunto que la sesión puede ver: admin todo; supervisor su alcance
    (incluye pendientes por revisar); usuario normal solo lo que creó y lo de
    sus areas asignadas. La muestra de Meta (hello_world) solo la ven
    admin/dev."""
    if _es_privilegiado(sesion):
        return list(plantillas)
    plantillas = [p for p in plantillas if not _es_plantilla_protegida(p)]
    permitidas = set(sesion.get("area_ids") or [])
    plantillas = [p for p in plantillas
                  if p.get("area_id") is None or p.get("area_id") in permitidas]
    if sesion.get("rol") != "supervisor":
        # Cuentas normales: globales aprobadas, lo de sus áreas asignadas
        # (cualquier estado) y lo propio pendiente/rechazado (para corregirlo).
        # Editar/eliminar sigue siendo solo del creador (salvo admin/dev).
        yo = (sesion.get("usuario") or "").strip().lower()
        plantillas = [p for p in plantillas
                      if (p.get("area_id") is None
                          and _aprobacion_plantilla(p) == "aprobada")
                      or p.get("area_id") in permitidas
                      or (_aprobacion_plantilla(p) != "aprobada"
                          and (p.get("creado_por") or "").strip().lower() == yo)]
    return plantillas


def listar_plantillas(sesion: dict = Depends(sesion_actual)):
    plantillas = _plantillas_visibles(sesion, leer_plantillas())
    return sorted(plantillas, key=lambda p: p.get("actualizada", 0), reverse=True)


async def generar_plantilla_ia(body: GenerarPlantillaIAIn,
                              sesion: dict = Depends(exigir("plantillas_editar"))):
    """Devuelve una sugerencia; no crea plantilla ni altera estados de Meta."""
    instruccion = validar_instruccion(body.instruccion)
    consumir_cuota(str(sesion.get("usuario") or ""))
    return {"borrador": await generar_borrador(instruccion)}


def _actualizar_estado_meta(p: dict) -> dict:
    """Consulta el estado real en Meta de una plantilla y actualiza sus campos.

    Si la consulta falla (Meta caído, rate limit, credenciales...) NO se pisa
    el último estado conocido: solo se registra el error. Esto importa sobre
    todo para el barrido automático (`_revisar_plantillas_pendientes`), que
    corre solo cada tantos minutos: una falla transitoria no debe hacer
    "desaparecer" una aprobación ya detectada.

    También registra `whatsapp_template_aprobada_en` (epoch ms) la primera vez
    que el estado pasa a APPROVED, para mostrar el aviso de «aprobada
    recientemente» un rato después de detectarlo (se limpia si deja de estar
    aprobada), y conserva la calificación de calidad reportada por Meta."""
    if p.get("encabezado_media_id") and not p.get("encabezado_meta_registrado"):
        p["whatsapp_template_status"] = None
        p["whatsapp_template_quality_score"] = None
        p["whatsapp_template_error"] = (p.get("whatsapp_template_error")
                                         or "El encabezado aún no se registró en Meta.")
        return p
    nombre_template = (p.get("whatsapp_template") or "").strip()
    if not nombre_template:
        p["whatsapp_template_status"] = None
        p["whatsapp_template_quality_score"] = None
        p["whatsapp_template_error"] = "Esta plantilla no tiene un template de Meta configurado"
        p["whatsapp_template_rejected_reason"] = None
        p["whatsapp_template_aprobada_en"] = None
        return p

    lang = (p.get("whatsapp_template_lang") or "").strip() or "es"
    servicio = _servicio_plantilla(p)
    resultado = servicio.estado_template_meta(nombre_template, lang)

    if not resultado.get("ok"):
        p["whatsapp_template_error"] = resultado.get("error")
        return p

    _guardar_estado_y_calidad_meta(
        p, resultado.get("status"), resultado.get("rejected_reason"),
        resultado.get("quality_score"),
    )
    p["whatsapp_template_error"] = None
    return p


def _detener_jobs_plantilla_no_aprobada(p: dict, estado: str | None) -> None:
    """Detiene los lotes cuando Meta retira APPROVED de la plantilla."""
    plantilla_id = p.get("id")
    meta_id = p.get("whatsapp_template_id")
    if plantilla_id is None and not meta_id:
        return
    with JOBS_LOCK:
        for jid, job in {**cola.consultar(), **JOBS}.items():
            if job.get("estado") in ("completado", "cancelado", "error"):
                continue
            plantilla_job = job.get("plantilla") or {}
            coincide = (
                (plantilla_id is not None and plantilla_job.get("id") == plantilla_id)
                or (meta_id and plantilla_job.get("whatsapp_template_id") == meta_id)
            )
            if coincide:
                if jid not in JOBS:
                    cola.controlar(jid, "cancelar")
                job["cancelado"] = True
                if estado == "PAUSED":
                    motivo = "Meta pausó esta plantilla."
                elif estado == "DISABLED":
                    motivo = "Meta deshabilitó esta plantilla."
                else:
                    motivo = f"Meta cambió la plantilla a {estado or 'un estado no aprobado'}."
                job["cancelado_motivo"] = (
                    f"{motivo} El envío se detuvo; inicia otro cuando vuelva a estar Aprobada."
                )


def _guardar_estado_y_calidad_meta(p: dict, estado: str | None,
                                   motivo: str | None = None,
                                   calidad: dict | str | None = None) -> bool:
    """Actualiza estado/calidad de Meta y corta envíos al detectar una pausa."""
    anterior = p.get("whatsapp_template_status")
    calidad_anterior = p.get("whatsapp_template_quality_score")
    p["whatsapp_template_status"] = estado
    p["whatsapp_template_rejected_reason"] = motivo
    p["whatsapp_template_quality_score"] = calidad
    if estado == "APPROVED" and anterior != "APPROVED":
        p["whatsapp_template_aprobada_en"] = int(time.time() * 1000)
    elif estado != "APPROVED":
        p["whatsapp_template_aprobada_en"] = None
    if anterior == "APPROVED" and estado != "APPROVED":
        _detener_jobs_plantilla_no_aprobada(p, estado)
    return anterior != estado or calidad_anterior != calidad


def _actualizar_estados_aprobados_meta(plantillas: list[dict]) -> bool:
    """Sondea en una sola consulta las aprobadas para detectar PAUSED/calidad."""
    aprobadas = [
        p for p in plantillas
        if not p.get("especial")
        and p.get("whatsapp_template_status") == "APPROVED"
        and (p.get("whatsapp_template") or "").strip()
        and (not p.get("encabezado_media_id") or p.get("encabezado_meta_registrado"))
    ]
    if not aprobadas:
        return False
    cambio = False
    for codigo in {p.get("centro_codigo") or "" for p in aprobadas}:
        grupo = [p for p in aprobadas if (p.get("centro_codigo") or "") == codigo]
        resultado = _servicio_plantilla(grupo[0]).listar_templates_meta()
        if not resultado.get("ok"):
            continue
        templates_meta = resultado.get("templates") or []
        for p in grupo:
            nombre = (p.get("whatsapp_template") or "").strip()
            idioma = (p.get("whatsapp_template_lang") or "").strip() or "es"
            meta = next((t for t in templates_meta
                         if t.get("name") == nombre and t.get("language") == idioma), None)
            if not meta:
                continue
            cambio = _guardar_estado_y_calidad_meta(
                p, meta.get("status"),
                meta.get("rejected_reason") or meta.get("reject_reason"),
                meta.get("quality_score"),
            ) or cambio
    return cambio


def estado_plantilla_meta(plantilla_id: int, sesion: dict = Depends(sesion_actual)):
    plantillas = leer_plantillas()
    p = next((x for x in plantillas if x["id"] == plantilla_id), None)
    if p is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if _aprobacion_plantilla(p) != "aprobada":
        raise HTTPException(400, detail="Aún no se envía a Meta: falta la aprobación interna.")

    p = _actualizar_estado_meta(p)
    escribir_plantillas(plantillas)
    return p


def actualizar_todos_estados_meta(sesion: dict = Depends(sesion_actual)):
    plantillas = leer_plantillas()
    for p in plantillas:
        if (p.get("whatsapp_template") or "").strip():
            _actualizar_estado_meta(p)
    escribir_plantillas(plantillas)
    # Se actualiza todo, pero cada cuenta solo recibe lo de su alcance.
    visibles = _plantillas_visibles(sesion, plantillas)
    return sorted(visibles, key=lambda p: p.get("actualizada", 0), reverse=True)


# --- Revisión automática del estado en Meta (cron) --------------------------
# Nadie tiene que apretar "Consultar estado": cada `plantillas_revision_minutos`
# este barrido consulta las plantillas que no están APPROVED y también sondea
# las aprobadas en una sola llamada para detectar pausas y cambios de calidad.
# Así se detectan aprobación, rechazo y PAUSED sin intervención manual; el
# frontend hace su polling cada 30 s y avisa con un toast apenas ve cambios.
def _revisar_plantillas_pendientes() -> None:
    try:
        plantillas = leer_plantillas()
        para_revisar = [
            p for p in plantillas
            if not p.get("especial")
            and (p.get("whatsapp_template") or "").strip()
            and p.get("whatsapp_template_status") != "APPROVED"
        ]
        cambio_aprobadas = _actualizar_estados_aprobados_meta(plantillas)
        for p in para_revisar:
            _actualizar_estado_meta(p)
        if para_revisar or cambio_aprobadas:
            escribir_plantillas(plantillas)
    except Exception as e:
        log_error("_revisar_plantillas_pendientes", e)
    finally:
        _programar_revision_plantillas()


def _programar_revision_plantillas(demora_seg: float | None = None) -> None:
    """Programa el próximo barrido según `plantillas_revision_minutos`
    (0 = desactivado). `demora_seg` fuerza una espera puntual en vez del
    intervalo completo: se usa para el primer chequeo al arrancar el
    servidor, así una aprobación/rechazo que ya estaba esperando se detecta
    en segundos y no hay que esperar el intervalo entero la primera vez."""
    try:
        minutos = float(config_get("plantillas_revision_minutos", "2") or 0)
    except (TypeError, ValueError):
        minutos = 5.0
    if minutos <= 0:
        return
    espera = demora_seg if demora_seg is not None else minutos * 60
    timer = threading.Timer(espera, _revisar_plantillas_pendientes)
    timer.daemon = True
    timer.start()


if not procesos.secundario and __name__ != "__mp_main__":
    _programar_revision_plantillas(demora_seg=20)


def _texto_desde_componentes(components: list) -> str:
    """Extrae el texto del componente BODY de un template de Meta y traduce
    sus placeholders {{1}}, {{2}}... a los comodines internos ({nombre},
    {apellido}, {nombre_paciente}, {nombre_doc}), para que una plantilla importada por «Sincronizar» se
    pueda usar igual que una creada acá.

    Si el template trae valores de ejemplo (`example.body_text`, los que esta
    app manda al crear un template — ver `WhatsAppService.COMODINES`) se usan
    para saber a qué comodín corresponde cada posición, sin importar el
    orden. Si no hay ejemplo (templates hechos a mano en Meta), se asume el
    orden habitual de esta app: {{1}} = nombre, {{2}} = apellido. Cualquier
    posición que no se pueda identificar queda como {variable}."""
    texto = ""
    ejemplos: list = []
    for c in components or []:
        if (c.get("type") or "").upper() == "BODY":
            texto = c.get("text", "") or ""
            cuerpo_ejemplo = (c.get("example") or {}).get("body_text") or []
            if cuerpo_ejemplo and isinstance(cuerpo_ejemplo[0], list):
                ejemplos = cuerpo_ejemplo[0]
            break
    if not texto or "{{" not in texto:
        return texto

    ejemplo_a_comodin = {
        str(valor).strip().lower(): clave for clave, valor in WhatsAppService.COMODINES.items()
    }
    orden_por_defecto = list(WhatsAppService.COMODINES.keys())

    def reemplazo(m: re.Match) -> str:
        n = int(m.group(1))
        valor_ejemplo = str(ejemplos[n - 1]).strip().lower() if n - 1 < len(ejemplos) else ""
        comodin = ejemplo_a_comodin.get(valor_ejemplo)
        if not comodin:
            comodin = orden_por_defecto[n - 1] if n <= len(orden_por_defecto) else "variable"
        return "{" + comodin + "}"

    return re.sub(r"\{\{(\d+)\}\}", reemplazo, texto)


def _nombre_libre(base: str, ocupados: set) -> str:
    """Genera un nombre no usado a partir de 'base', agregando ' (2)', ' (3)'..."""
    nombre = base
    i = 2
    while nombre.lower() in ocupados:
        nombre = f"{base} ({i})"
        i += 1
    ocupados.add(nombre.lower())
    return nombre


def _clave_libre(base: str, ocupadas: set) -> str:
    """Genera una clave no usada a partir de 'base', agregando '_2', '_3'..."""
    clave = base
    i = 2
    while clave in ocupadas:
        clave = f"{base}_{i}"
        i += 1
    ocupadas.add(clave)
    return clave


def _coincidencia_template_meta(plantilla: dict, templates: list) -> dict | None:
    nombre = (plantilla.get("whatsapp_template") or "").strip()
    if not nombre:
        return None
    idioma = (plantilla.get("whatsapp_template_lang") or "").strip() or "es"
    meta_id = str(plantilla.get("whatsapp_template_id") or "").strip()
    return (next((t for t in templates if meta_id and str(t.get("id")) == meta_id), None)
            or next((t for t in templates if t.get("name") == nombre
                     and t.get("language") == idioma), None))


def _plantillas_ausentes_meta(plantillas: list[dict], templates: list[dict]) -> list[dict]:
    """Solo registros antes vinculados a Meta; no borra borradores locales."""
    vinculadas = [p for p in plantillas
                  if not p.get("especial") and not _es_plantilla_protegida(p)
                  and _aprobacion_plantilla(p) == "aprobada"
                  and (p.get("whatsapp_template_id") or p.get("whatsapp_template_status")
                       or str(p.get("whatsapp_template_error") or "").startswith("No se encontró el template"))]
    if not templates and vinculadas:
        raise HTTPException(502, detail="Meta devolvió una lista vacía. No se eliminará ninguna plantilla; verifica la cuenta de WhatsApp Business y vuelve a intentarlo.")
    return [p for p in vinculadas if _coincidencia_template_meta(p, templates) is None]


def _plantilla_en_clinica(plantilla: dict, codigo: str, templates: list[dict]) -> bool:
    asignada = plantilla.get("centro_codigo")
    if asignada:
        return asignada == codigo
    # Solo asociar registros históricos sin clínica si coincide el ID exacto
    # que Meta devolvió desde la WABA seleccionada. El nombre puede repetirse.
    meta_id = str(plantilla.get("whatsapp_template_id") or "").strip()
    return bool(meta_id and any(str(t.get("id") or "") == meta_id for t in templates))


def _consultar_templates_meta(centro: str) -> list:
    config = config_all(refresh=True)
    try:
        canal = resolver_centro(centro, config)
    except ValueError:
        raise HTTPException(422, detail="Selecciona una clínica activa para sincronizar.")
    if not canal["configured"]:
        raise HTTPException(409, detail=f"{canal['nombre']}: {', '.join(canal['problemas'])}.")
    ok, mensaje = verificar_canal_meta(canal, config)
    if not ok:
        raise HTTPException(409, detail=mensaje)
    resultado = WhatsAppService(phone_number_id=canal["phoneNumberId"]).listar_templates_meta()
    if not resultado["ok"]:
        raise HTTPException(502, detail=f"No se pudo consultar los templates en Meta: {resultado['error']}")
    return resultado["templates"]


def _descargar_encabezado_template_meta(template: dict, media_actual: str | None = None) -> str | None:
    encabezado = next((c for c in template.get("components") or []
                       if (c.get("type") or "").upper() == "HEADER"), None)
    formato = (encabezado or {}).get("format", "").upper()
    if formato not in ("IMAGE", "VIDEO"):
        return None
    referencias = ((encabezado.get("example") or {}).get("header_handle") or [])
    url = referencias[0] if isinstance(referencias, list) and referencias else ""
    if not isinstance(url, str) or not url:
        raise HTTPException(502, detail="Meta no entregó el archivo del encabezado multimedia.")
    datos = descargar_media_meta(url)
    if media_actual:
        try:
            media = obtener_media(media_actual)
            if media["formato_meta"] == formato and ruta_media(media).read_bytes() == datos:
                return media_actual
        except (HTTPException, OSError):
            pass
    return guardar_media_importada(datos, formato)["id"]


def preparar_sincronizacion_plantillas(centro: str,
                                      sesion: dict = Depends(exigir("mensajeria"))):
    """Consulta sin guardar para elegir un área por cada plantilla nueva."""
    templates = _consultar_templates_meta(centro)
    plantillas = leer_plantillas()
    propias = [p for p in plantillas if _plantilla_en_clinica(p, centro, templates)]
    eliminadas = _plantillas_ausentes_meta(propias, templates)
    existentes = {_match.get("id") for p in propias
                  if (_match := _coincidencia_template_meta(p, templates))}
    return {"nuevas": [{"id": str(t["id"]), "nombre": t.get("name"),
                        "idioma": t.get("language")}
                       for t in templates if t.get("id") not in existentes],
            "eliminadas": [{"id": p["id"], "nombre": p.get("nombre")}
                           for p in _plantillas_visibles(sesion, eliminadas)],
            "puede_eliminar": _es_privilegiado(sesion)}


def sincronizar_plantillas_meta(body: SincronizarPlantillasIn,
                               sesion: dict = Depends(exigir("mensajeria"))):
    """Solo lee de Meta (no crea ni edita nada allá), así que no hace falta
    el permiso de edición de plantillas: alcanza con poder ver Mensajería.

    Meta es la fuente de verdad para los templates: esta cuenta no tiene
    permiso para crear/editar templates vía API, así que se gestionan a mano
    en Meta y aquí solo se leen (GET). Esta acción:
      - Actualiza el estado/id/categoría de las plantillas locales que ya
        tienen un 'whatsapp_template' configurado, contra lo que hay en Meta.
      - Elimina las copias locales previamente vinculadas que ya no existen
        en Meta, solo tras mostrarlas y confirmarlas en la previsualización.
      - Importa como plantillas nuevas los templates que existen en Meta y
        todavía no tienen una plantilla local asociada.
    No crea ni edita nada en Meta, solo lee."""
    templates_meta = _consultar_templates_meta(body.centro)
    plantillas = leer_plantillas()
    propias = [p for p in plantillas if _plantilla_en_clinica(p, body.centro, templates_meta)]
    siguiente_id = max((p["id"] for p in plantillas), default=0) + 1
    ausentes = _plantillas_ausentes_meta(propias, templates_meta)
    if _es_privilegiado(sesion):
        ids_ausentes = {p["id"] for p in ausentes}
        if ids_ausentes != set(body.eliminadas) or len(body.eliminadas) != len(ids_ausentes):
            raise HTTPException(409, detail="Cambió la lista de plantillas eliminadas en Meta. Abre Sincronizar de nuevo para revisarla.")
    else:
        if body.eliminadas:
            raise HTTPException(403, detail="Solo administradores y desarrolladores pueden quitar plantillas eliminadas en Meta.")
        # Conserva para usuarios no privilegiados la sincronización de estado e
        # importación; la limpieza queda pendiente para admin/dev.
        ausentes = []
        ids_ausentes = set()

    # Validar todas las asignaciones antes de modificar registros. Una plantilla
    # llegada desde la previsualización obliga a elegir su área, nunca se importa
    # global por omisión. Las existentes conservan su asociación.
    locales_por_id = {match.get("id"): p for p in propias
                     if (match := _coincidencia_template_meta(p, templates_meta))}
    existentes = set(locales_por_id)
    nuevas = [t for t in templates_meta if t.get("id") not in existentes]
    if any(str(t["id"]) not in body.asignaciones for t in nuevas):
        raise HTTPException(409, detail="Elige un área para cada plantilla nueva. Vuelve a abrir Sincronizar para actualizar la lista.")
    areas_importacion = {str(t["id"]): _validar_plantilla_area(
        sesion, body.asignaciones[str(t["id"])]) for t in nuevas}

    # Descargar antes de modificar el listado: si Meta falla, no se guarda una
    # sincronización con encabezados incompletos.
    medios_meta = {}
    for template in templates_meta:
        local = locales_por_id.get(template["id"])
        medios_meta[template["id"]] = _descargar_encabezado_template_meta(
            template, (local or {}).get("encabezado_media_id"))

    if ids_ausentes:
        plantillas = [p for p in plantillas if p["id"] not in ids_ausentes]

    usados_id = set()
    actualizadas = 0
    for p in plantillas:
        if not _plantilla_en_clinica(p, body.centro, templates_meta):
            continue
        nombre_tpl = (p.get("whatsapp_template") or "").strip()
        if not nombre_tpl:
            continue
        lang = (p.get("whatsapp_template_lang") or "").strip() or "es"
        match = _coincidencia_template_meta(p, templates_meta)

        if match:
            # Enlaza una plantilla histórica solo tras identificarla por ID
            # dentro de la WABA de esta clínica.
            era_historica = not p.get("centro_codigo")
            if era_historica:
                p["centro_codigo"] = body.centro
            usados_id.add(match.get("id"))
            media_importada = medios_meta.get(match.get("id"))
            componentes_meta = componentes_para_vista(match.get("components"))
            if componentes_meta["botones"] is None:
                componentes_meta["botones"] = []
            # Meta conserva la forma del botón, pero no nuestra acción local
            # (interés, baja, consulta). Retenerla si el botón sigue igual.
            botones_meta = componentes_meta.get("botones")
            if botones_meta is not None:
                for boton_meta in botones_meta:
                    for boton_local in p.get("botones") or []:
                        if (boton_meta.get("tipo") == "url" and boton_local.get("crm_mensaje")
                                and boton_meta.get("url") == boton_local.get("url")
                                and boton_meta.get("texto") == boton_local.get("texto")):
                            boton_meta["crm_mensaje"] = boton_local["crm_mensaje"]
                            break
                        if (boton_meta.get("tipo") == "respuesta"
                                and boton_local.get("tipo") == "respuesta"
                                and boton_meta.get("texto") == boton_local.get("texto")):
                            boton_meta["accion"] = boton_local.get("accion") or boton_meta.get("accion")
                            if boton_local.get("crm_mensaje"):
                                boton_meta["crm_mensaje"] = boton_local["crm_mensaje"]
                            if boton_meta["accion"] == "opciones":
                                boton_meta["opciones"] = boton_local.get("opciones")
                            break

            # Meta es la fuente de verdad: el texto que realmente se envía es
            # el que está aprobado allá, no esta copia local. Por eso el
            # texto siempre se trae de Meta al sincronizar (si sus
            # componentes traen algo utilizable) — antes esto solo pasaba
            # si el texto local todavía tenía placeholders crudos ({{1}}...),
            # así que una plantilla ya "limpia" quedaba congelada para
            # siempre y nunca reflejaba un cambio hecho en Meta o en otro
            # servidor.
            texto_actual = p.get("texto") or ""
            texto_nuevo = texto_actual
            texto_traducido = _texto_desde_componentes(match.get("components"))
            if texto_traducido:
                texto_nuevo = texto_traducido

            cambio = (
                era_historica
                or p.get("whatsapp_template_id") != match.get("id")
                or p.get("whatsapp_template_status") != match.get("status")
                or p.get("whatsapp_template_categoria") != match.get("category")
                or p.get("whatsapp_template_quality_score") != match.get("quality_score")
                or texto_nuevo != texto_actual
                or p.get("botones") != botones_meta
                or (media_importada is not None and
                    (p.get("encabezado_media_id") != media_importada
                     or not p.get("encabezado_meta_registrado")))
            )
            actualizadas += 1 if cambio else 0
            p["whatsapp_template_id"] = match.get("id")
            if media_importada is not None:
                p["encabezado_media_id"] = media_importada
                p["encabezado_meta_registrado"] = True
            estado_meta = (match.get("status") if not p.get("encabezado_media_id")
                           or p.get("encabezado_meta_registrado") else None)
            _guardar_estado_y_calidad_meta(
                p, estado_meta,
                match.get("rejected_reason") or match.get("reject_reason"),
                match.get("quality_score"),
            )
            p["whatsapp_template_categoria"] = match.get("category") or p.get("whatsapp_template_categoria")
            p["whatsapp_template_lang"] = match.get("language") or lang
            p["whatsapp_template_error"] = (None if not p.get("encabezado_media_id")
                                             or p.get("encabezado_meta_registrado")
                                             else p.get("whatsapp_template_error")
                                             or "El encabezado aún no se registró en Meta.")
            p["texto"] = texto_nuevo
            p.update(componentes_meta)
        # Un borrador local sin vínculo con Meta se conserva sin modificar.

    nombres_ocupados = {p["nombre"].lower() for p in plantillas}
    claves_ocupadas = {p["clave"] for p in plantillas}
    creadas = 0

    for t in templates_meta:
        if t.get("id") in usados_id:
            continue
        nombre_base = (t.get("name") or "").replace("_", " ").strip().capitalize() or "Template de Meta"
        nombre = _nombre_libre(nombre_base, nombres_ocupados)
        clave = _clave_libre(slug(nombre), claves_ocupadas)

        componentes_nuevos = componentes_para_vista(t.get("components"))
        if componentes_nuevos["botones"] is None:
            componentes_nuevos["botones"] = []
        plantillas.append({
            "id": siguiente_id,
            "clave": clave,
            "nombre": nombre,
            "centro_codigo": body.centro,
            "area_id": areas_importacion[str(t["id"])],
            "texto": _texto_desde_componentes(t.get("components")),
            "whatsapp_template": t.get("name"),
            "whatsapp_template_lang": t.get("language"),
            "whatsapp_template_categoria": t.get("category"),
            "whatsapp_template_id": t.get("id"),
            "whatsapp_template_status": t.get("status"),
            "whatsapp_template_quality_score": t.get("quality_score"),
            "whatsapp_template_rejected_reason": t.get("rejected_reason") or t.get("reject_reason"),
            "whatsapp_template_error": None,
            "encabezado_media_id": medios_meta.get(t["id"]),
            "encabezado_meta_registrado": bool(medios_meta.get(t["id"])),
            **componentes_nuevos,
            "actualizada": int(time.time() * 1000),
        })
        siguiente_id += 1
        creadas += 1

    if ausentes:
        _resguardar_plantillas_antes_limpieza()
    escribir_plantillas(plantillas)
    for p in ausentes:
        _detener_jobs_plantilla_no_aprobada(p, None)
        auditoria_registrar(sesion.get("usuario", ""), "plantilla_ausente_meta_eliminada",
                            str(p.get("clave") or ""),
                            f"Sincronización: «{p.get('nombre', '')}» ya no existe en Meta; ID local {p['id']}.")
    return {
        "creadas": creadas,
        "actualizadas": actualizadas,
        "eliminadas": len(ausentes),
        "total_meta": len(templates_meta),
        # Cada cuenta solo recibe las plantillas de su alcance.
        "plantillas": sorted(_plantillas_visibles(sesion, plantillas),
                             key=lambda p: p.get("actualizada", 0), reverse=True),
    }


# --- Aprobación interna de plantillas (previa a Meta) ------------------------
# Un usuario normal puede crear plantillas, pero nacen "pendientes" y NO se
# registran en Meta hasta que un administrador, desarrollador o supervisor las
# aprueba. Las plantillas antiguas (sin el campo) cuentan como "aprobadas".
def _aprobacion_plantilla(p: dict) -> str:
    return p.get("aprobacion_estado") or "aprobada"


def _registro_meta_fallido(p: dict) -> bool:
    """Registro local sin template de Meta tras un fallo de integración."""
    return (not p.get("especial") and _aprobacion_plantilla(p) == "aprobada"
            and not p.get("whatsapp_template_id")
            and not p.get("whatsapp_template_status")
            and bool(p.get("whatsapp_template_error")))


def reintentar_registro_plantilla(plantilla_id: int,
                                 sesion: dict = Depends(exigir("plantillas_editar"))):
    plantillas = leer_plantillas()
    p = next((item for item in plantillas if item["id"] == plantilla_id), None)
    if p is None:
        raise HTTPException(404, detail="Plantilla no encontrada.")
    if not _registro_meta_fallido(p) or _es_plantilla_protegida(p):
        raise HTTPException(409, detail="Esta plantilla no tiene un registro fallido que reintentar.")
    if not (_es_privilegiado(sesion) or _es_creador_plantilla(p, sesion)):
        raise HTTPException(403, detail="Solo puedes gestionar las plantillas que creaste.")
    _exigir_plantilla_en_alcance(sesion, p)
    _validar_categoria_template(p.get("whatsapp_template_categoria"))
    _validar_media_plantilla(p.get("encabezado_media_id"), sesion, p)
    _exigir_revision_valida(p)
    _registrar_template_meta(p)
    escribir_plantillas(plantillas)
    if p.get("whatsapp_template_error") and not p.get("whatsapp_template_status"):
        raise HTTPException(502, detail=p["whatsapp_template_error"])
    auditoria_registrar(sesion.get("usuario", ""), "plantilla_registro_meta_reintentado",
                        p.get("clave", ""), f"Reintentó registrar «{p.get('nombre', '')}» en Meta")
    return p


def _puede_aprobar_plantillas(sesion: dict) -> bool:
    return _es_privilegiado(sesion) or sesion.get("rol") == "supervisor"


def _es_creador_plantilla(p: dict, sesion: dict) -> bool:
    yo = (sesion.get("usuario") or "").strip().lower()
    return bool(yo) and (p.get("creado_por") or "").strip().lower() == yo


def _validar_media_plantilla(media_id: str | None, sesion: dict,
                            plantilla_actual: dict | None = None,
                            centro_codigo: str | None = None) -> str | None:
    if not media_id:
        return None
    if not app_id_centro(centro_codigo or (plantilla_actual or {}).get("centro_codigo")):
        raise HTTPException(400, detail="Configura el App ID de Meta de esta clínica antes de guardar una plantilla con encabezado.")
    metadata = obtener_media(media_id)
    if (metadata["creador"] != (sesion.get("usuario") or "").lower()
            and not _es_privilegiado(sesion)
            and media_id != (plantilla_actual or {}).get("encabezado_media_id")):
        raise HTTPException(403, detail="No puedes usar este encabezado multimedia.")
    return media_id


def _resolver_botones_crm(botones, centro):
    """Convierte el botón de interés en respuesta rápida y conserva su texto local."""
    if botones is None:
        return None
    resultado = []
    for boton in botones:
        if not isinstance(boton, dict) or boton.get("tipo") != "crm":
            resultado.append(boton)
            continue
        mensaje = boton.get("crm_mensaje")
        if mensaje is None:
            mensaje = ""
        if not isinstance(mensaje, str) or len(mensaje.strip()) > 500:
            raise HTTPException(400, detail="El mensaje preparado del CRM admite hasta 500 caracteres.")
        if re.search(r"[{}]", mensaje):
            raise HTTPException(400, detail="El mensaje preparado del CRM debe ser fijo y no admite variables.")
        resultado.append({"tipo": "respuesta", "texto": boton.get("texto") or "Me interesa",
                          "accion": "interes", "crm_mensaje": mensaje.strip()})
    return resultado


def _botones_borrador(botones, centro, categoria):
    if botones is None and categoria == "UTILITY":
        return [{"tipo": "respuesta", "texto": "Dar de baja", "accion": "baja"}]
    return _resolver_botones_crm(botones, centro)


def _validar_botones_obligatorios(botones, texto="", categoria="MARKETING"):
    """Los avisos informativos conservan la baja sin exigir respuestas comerciales."""
    reagendar = bool({"nombre_paciente", "nombre_doc"}.intersection(variables_del_cuerpo(texto)))
    if isinstance(botones, list) and botones and isinstance(botones[0], dict):
        reagendar = reagendar or botones[0].get("accion") == "reagendar"
    if categoria == "UTILITY" and not reagendar:
        if not any(isinstance(b, dict) and b.get("tipo") == "respuesta" and b.get("accion") == "baja"
                   for b in botones or []):
            raise HTTPException(400, detail="Incluye el botón Dar de baja en el aviso de utilidad.")
        return
    primero = (isinstance(botones, list) and len(botones) == 3
                and isinstance(botones[0], dict) and
                ((botones[0].get("tipo") == "respuesta" and botones[0].get("accion") == "reagendar")
                 if reagendar else
                 (botones[0].get("tipo") == "respuesta" and botones[0].get("accion") == "interes")))
    valido = (primero and all(isinstance(b, dict) for b in botones)
              and botones[1].get("tipo") == "respuesta"
              and botones[1].get("accion") == "desinteres"
              and botones[1].get("texto") == "No me interesa"
              and botones[2].get("tipo") == "respuesta"
              and botones[2].get("accion") == "baja"
              and botones[2].get("texto") == "Dar de baja")
    if not valido:
        primero_nombre = "Sí, quiero reagendar" if reagendar else "Me interesa"
        raise HTTPException(400, detail=(f"La plantilla debe tener estos tres botones en orden: "
                            f"{primero_nombre}, No me interesa y Dar de baja."))


class MensajePreparadoPlantillaIn(BaseModel):
    mensaje: str = Field(default="", max_length=500)
    anterior: str = Field(default="", max_length=500)
    tipo: str


@app.put("/api/plantillas/{plantilla_id}/mensaje-preparado")
def guardar_mensaje_preparado_plantilla(plantilla_id: int, body: MensajePreparadoPlantillaIn,
                                       sesion: dict = Depends(exigir("plantillas_editar"))):
    plantillas = leer_plantillas()
    p = next((p for p in plantillas if p.get("id") == plantilla_id), None)
    if not p or p.get("especial") or _es_plantilla_protegida(p):
        raise HTTPException(404, detail="Plantilla no disponible.")
    if not (_es_privilegiado(sesion) or _es_creador_plantilla(p, sesion)):
        raise HTTPException(403, detail="Solo puedes editar tus plantillas.")
    _exigir_plantilla_en_alcance(sesion, p)
    mensaje = body.mensaje.strip()
    if any(ord(c) < 32 and c not in "\n\t" for c in mensaje):
        raise HTTPException(422, detail="El mensaje contiene caracteres no permitidos.")
    botones = p.get("botones")
    if botones is None:
        botones = presentar_plantilla(p)["botones"]
    if not isinstance(botones, list):
        raise HTTPException(409, detail="La plantilla no tiene botones compatibles.")
    botones = [dict(b) for b in botones]
    interes = next((b for b in botones if b.get("tipo") == "respuesta" and b.get("accion") == "interes"), None)
    reagendar = next((b for b in botones if b.get("tipo") == "respuesta" and b.get("accion") == "reagendar"), None)
    if body.tipo == "interes" and interes is not None:
        actual = interes.get("crm_mensaje") or ""
        if re.search(r"[{}]", mensaje):
            raise HTTPException(422, detail="El mensaje de interés no admite variables.")
        if actual != body.anterior:
            raise HTTPException(409, detail="El mensaje cambió en otra sesión. Actualiza antes de guardar.")
        interes["crm_mensaje"] = mensaje
        p["botones"] = botones
    elif body.tipo == "reagendar" and reagendar is not None:
        actual = p.get("mensaje_preparado_reagendar") or ""
        if actual != body.anterior:
            raise HTTPException(409, detail="El mensaje cambió en otra sesión. Actualiza antes de guardar.")
        variables = set(re.findall(r"\{([^{}]+)\}", mensaje))
        resto = re.sub(r"\{[^{}]+\}", "", mensaje)
        if mensaje and (variables != {"paciente_nombre", "doctor_nombre", "clinica_nombre"}
                        or "{" in resto or "}" in resto):
            raise HTTPException(422, detail="Incluye {paciente_nombre}, {doctor_nombre} y {clinica_nombre} sin otras variables.")
        p["mensaje_preparado_reagendar"] = mensaje
    else:
        raise HTTPException(400, detail="El botón no permite editar ese mensaje preparado.")
    p["actualizada"] = int(time.time() * 1000)
    escribir_plantillas(plantillas)
    try:
        auditoria_registrar(sesion.get("usuario", ""), "mensaje_preparado_plantilla", p.get("clave", ""),
                            "Mensaje preparado de plantilla actualizado")
    except Exception as exc:
        log_error("auditar mensaje preparado de plantilla", exc, solo_tipo=True)
    return {"mensaje": mensaje, "plantilla": p}


def _exigir_revision_valida(plantilla: dict, ejemplos: dict | None = None) -> dict:
    vista = presentar_plantilla(plantilla, ejemplos)
    if vista["errores"]:
        raise HTTPException(400, detail=" ".join(vista["errores"]))
    return vista


def previsualizar_plantilla(body: PlantillaPreviaIn,
                           sesion: dict = Depends(exigir("mensajeria"))):
    actual = None
    if body.plantilla_id is not None:
        actual = next((p for p in _plantillas_visibles(sesion, leer_plantillas())
                       if p["id"] == body.plantilla_id), None)
        if actual is None:
            raise HTTPException(404, detail="Plantilla no encontrada.")
    media_id = (body.encabezado_media_id if "encabezado_media_id" in body.model_fields_set
                else (actual or {}).get("encabezado_media_id"))
    encabezado_texto = (body.encabezado_texto if "encabezado_texto" in body.model_fields_set
                        else (actual or {}).get("encabezado_texto")) or ""
    pie_texto = (body.pie_texto if "pie_texto" in body.model_fields_set
                 else (actual or {}).get("pie_texto")) or ""
    if media_id:
        media = obtener_media(media_id)
        if (media["creador"] != (sesion.get("usuario") or "").lower()
                and media_id != (actual or {}).get("encabezado_media_id")
                and not _es_privilegiado(sesion)):
            raise HTTPException(403, detail="No puedes previsualizar ese encabezado.")
    borrador = dict(actual or {})
    borrador["texto"] = body.texto
    borrador["encabezado_media_id"] = media_id
    borrador["encabezado_texto"] = encabezado_texto
    borrador["pie_texto"] = pie_texto
    categoria = _validar_categoria_template(body.whatsapp_template_categoria or
                                            borrador.get("whatsapp_template_categoria") or "MARKETING")
    if "botones" in body.model_fields_set or not actual:
        borrador["botones"] = _botones_borrador(
            body.botones, body.centro or borrador.get("centro_codigo"), categoria)
    if (media_id != (actual or {}).get("encabezado_media_id") or
            encabezado_texto != ((actual or {}).get("encabezado_texto") or "")):
        borrador["whatsapp_header_format"] = None
        borrador["encabezado_meta_registrado"] = False
    vista = presentar_plantilla(borrador, body.ejemplos)
    if not actual or not _es_plantilla_protegida(actual):
        try:
            _validar_botones_obligatorios(vista["botones"], borrador["texto"], categoria)
        except HTTPException as exc:
            vista["errores"].append(exc.detail)
    if not actual:
        vista["avisos"].append("Guarda la plantilla y espera la aprobación de Meta para enviar una prueba.")
    elif actual.get("whatsapp_template_status") != "APPROVED":
        vista["avisos"].append(_mensaje_estado_meta_no_enviable(
            actual.get("whatsapp_template_status"), "enviar una prueba",
        ))
    elif _aprobacion_plantilla(actual) != "aprobada":
        vista["avisos"].append("La prueba estará disponible cuando la plantilla tenga aprobación interna.")
    elif (config_get("metodo_envio") or "").strip() != "api_oficial":
        vista["avisos"].append("Activa api_oficial para hacer una prueba real.")
    if actual and (body.texto != actual.get("texto") or
                   media_id != actual.get("encabezado_media_id") or
                   encabezado_texto != (actual.get("encabezado_texto") or "") or
                   pie_texto != (actual.get("pie_texto") or "") or
                   ("botones" in body.model_fields_set and
                    [{k: v for k, v in b.items() if k != "crm_mensaje"} for b in
                     presentar_plantilla({**actual, "botones": borrador["botones"]})["botones"]] !=
                    [{k: v for k, v in b.items() if k != "crm_mensaje"} for b in
                     presentar_plantilla(actual)["botones"]])):
        vista["avisos"].append("Estos cambios requieren guardar y esperar una nueva revisión de Meta.")
    vista["puede_enviar_prueba"] = bool(actual and not vista["errores"]
                                      and not vista["avisos"]
                                      and actual.get("whatsapp_template_status") == "APPROVED"
                                      and _aprobacion_plantilla(actual) == "aprobada")
    return vista


def destinatarios_prueba_plantilla(sesion: dict = Depends(exigir("mensajeria"))):
    ambiente = config_get("entorno", "desarrollo").strip().lower()
    return {"ambiente": ambiente, "telefonos": sorted(_numeros_prueba_editables(ambiente))}


_pruebas_plantilla_en_curso: set[tuple[int, str]] = set()
_pruebas_plantilla_ultima: dict[tuple[int, str], float] = {}
_pruebas_plantilla_lock = threading.Lock()


def enviar_prueba_plantilla(plantilla_id: int, body: PruebaPlantillaIn,
                           sesion: dict = Depends(exigir("mensajeria"))):
    """Un solo mensaje a un número de prueba; sin job, lote ni log de campañas."""
    plantilla = next((p for p in _plantillas_visibles(sesion, leer_plantillas())
                      if p["id"] == plantilla_id), None)
    if plantilla is None:
        raise HTTPException(404, detail="Plantilla no encontrada.")
    if plantilla.get("especial"):
        raise HTTPException(400, detail="La plantilla no está disponible para pruebas.")
    if plantilla.get("whatsapp_template_status") != "APPROVED":
        raise HTTPException(400, detail=_mensaje_estado_meta_no_enviable(
            plantilla.get("whatsapp_template_status"), "enviar una prueba",
        ))
    if _aprobacion_plantilla(plantilla) != "aprobada":
        raise HTTPException(400, detail="Espera la aprobación interna y de Meta antes de enviar una prueba.")
    if plantilla.get("encabezado_media_id") and not plantilla.get("encabezado_meta_registrado"):
        raise HTTPException(400, detail="El encabezado aún no está registrado en Meta.")
    telefono = normalizar_telefono(body.telefono)
    ambiente = config_get("entorno", "desarrollo").strip().lower()
    if telefono is None or telefono not in _numeros_prueba_editables(ambiente):
        raise HTTPException(403, detail="Elige un número de prueba autorizado en Configuración.")
    with conectar() as conn, conn.cursor() as cur:
        if reservas_programadas.telefono_reservado(cur, telefono):
            raise HTTPException(409, detail="El número está reservado para un envío programado.")
    if (config_get("metodo_envio") or "").strip() != "api_oficial":
        raise HTTPException(400, detail="Activa api_oficial para enviar una prueba real.")
    centro_plantilla = plantilla.get("centro_codigo")
    if not centro_plantilla:
        raise HTTPException(409, detail="Esta plantilla no tiene un centro emisor asociado. Sincronízala desde su clínica antes de probarla.")
    emisor = _exigir_centro_envio(centro_plantilla)
    servicio_wa = WhatsAppService(phone_number_id=emisor["phoneNumberId"])
    if not servicio_wa.configurada():
        raise HTTPException(400, detail="Configura el token y el número emisor de Meta antes de probar.")
    vista = presentar_plantilla(plantilla, body.ejemplos)
    if vista["errores"]:
        raise HTTPException(400, detail=" ".join(vista["errores"]))
    llave = (plantilla_id, telefono, emisor["codigo"])
    with _pruebas_plantilla_lock:
        if llave in _pruebas_plantilla_en_curso:
            raise HTTPException(429, detail="Ya hay una prueba en curso para este número. Espera a que termine.")
        segundos_restantes = math.ceil(
            30 - (time.monotonic() - _pruebas_plantilla_ultima.get(llave, -1e9)))
        if segundos_restantes > 0:
            raise HTTPException(
                429,
                detail=f"Espera {segundos_restantes} segundo{'s' if segundos_restantes != 1 else ''} antes de repetir esta prueba.",
                headers={"Retry-After": str(segundos_restantes)},
            )
        _pruebas_plantilla_en_curso.add(llave)
    try:
        ok, message_id, error, _ = asyncio.run(servicio_wa.enviar(
            telefono, vista["cuerpo"], plantilla=plantilla,
            variables=vista["ejemplos"], es_prueba=True))
        if not ok:
            log_error(f"Prueba de plantilla {plantilla_id}: Meta no aceptó el envío")
            raise HTTPException(502, detail=error or "Meta no aceptó el mensaje de prueba.")
        with _pruebas_plantilla_lock:
            _pruebas_plantilla_ultima[llave] = time.monotonic()
        advertencia_contexto = False
        try:
            _guardar_contexto_prueba(message_id, telefono, emisor, plantilla, ambiente, vista["ejemplos"])
        except Exception as exc:
            advertencia_contexto = True
            log_error("prueba de plantilla: no se pudo guardar el contexto de respuesta", exc, solo_tipo=True)
        estado_meta = servicio_wa.ultimo_estado_meta or "accepted"
        print(f"[PRUEBA PLANTILLA] id={plantilla_id} centro={emisor['codigo']} "
              f"message_id={message_id} estado_meta={estado_meta}", flush=True)
        try:
            auditoria_registrar(sesion.get("usuario", ""), "plantilla_prueba_enviada",
                                plantilla.get("clave", ""), "Prueba unitaria aceptada por Meta")
        except Exception as exc:
            log_error(f"Prueba de plantilla {plantilla_id}: no se pudo auditar", exc)
        retenido = estado_meta == "held_for_quality_assessment"
        pausado = estado_meta == "paused"
        return {"ok": True, "message_id": message_id, "centro": emisor["codigo"],
                "advertencia_contexto": advertencia_contexto,
                "estado_meta": estado_meta,
                "mensaje": ("Meta retuvo la prueba para evaluar la calidad de la plantilla. "
                            "Aún no se envió al teléfono."
                            if retenido else
                            "Meta pausó la entrega de esta prueba. Revisa el estado de la plantilla."
                            if pausado else
                            "Meta aceptó la prueba, pero no se pudo guardar el contexto para responder. Revisa los logs."
                            if advertencia_contexto else
                            "Meta aceptó la prueba; la entrega aún debe confirmarse por webhook.")}
    except HTTPException:
        raise
    except Exception as exc:
        log_error(f"Prueba de plantilla {plantilla_id}: error de integración", exc)
        raise HTTPException(502, detail="No se pudo contactar a Meta. Revisa la configuración y vuelve a intentar.") from exc
    finally:
        with _pruebas_plantilla_lock:
            _pruebas_plantilla_en_curso.discard(llave)


async def subir_encabezado_plantilla(
        archivo: UploadFile = File(...),
        sesion: dict = Depends(exigir("plantillas_editar"))):
    datos = await archivo.read(MAX_MEDIA_BYTES + 1)
    metadata = guardar_media(datos, sesion.get("usuario") or "")
    return {"id": metadata["id"], "tipo": metadata["tipo"],
            "url": f"/api/plantillas/media/{metadata['id']}"}


def ver_encabezado_plantilla(media_id: str,
                            sesion: dict = Depends(exigir("mensajeria"))):
    metadata = obtener_media(media_id)
    visibles = _plantillas_visibles(sesion, leer_plantillas())
    if (metadata["creador"] != (sesion.get("usuario") or "").lower()
            and not any(p.get("encabezado_media_id") == media_id for p in visibles)):
        raise HTTPException(403, detail="No tienes acceso a este encabezado.")
    return FileResponse(ruta_media(metadata, vista=True),
                        media_type=metadata["mime_vista"],
                        headers={"X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "private, max-age=300"})


def crear_plantilla(body: PlantillaIn, sesion: dict = Depends(exigir("plantillas_editar"))):
    if not body.nombre.strip() or not body.texto.strip():
        raise HTTPException(400, detail="Nombre y mensaje son obligatorios")
    if len(body.texto) > MAX_TEXTO_PLANTILLA:
        raise HTTPException(400, detail=f"El mensaje supera el limite de {MAX_TEXTO_PLANTILLA} caracteres")
    categoria = _validar_categoria_template(body.whatsapp_template_categoria)
    if body.centro and body.centro not in catalogo_centros():
        raise HTTPException(422, detail="Selecciona una clínica activa para esta plantilla.")
    esp_id = _validar_plantilla_area(sesion, body.area_id)
    media_id = _validar_media_plantilla(body.encabezado_media_id, sesion, centro_codigo=body.centro)
    encabezado_texto = body.encabezado_texto or ""
    pie_texto = (body.pie_texto or "").strip()
    vista = _exigir_revision_valida({"texto": body.texto, "encabezado_media_id": media_id,
                                     "encabezado_texto": encabezado_texto,
                                     "pie_texto": pie_texto, "botones": _botones_borrador(body.botones, body.centro, categoria)}, body.ejemplos)

    _validar_botones_obligatorios(vista["botones"], body.texto, categoria)
    plantillas = leer_plantillas()
    clave = slug(body.clave or body.nombre)

    if any((p.get("nombre") or "").strip().lower() == body.nombre.strip().lower() for p in plantillas):
        raise HTTPException(409, detail="Ya existe una plantilla con ese nombre")
    if clave == CALL_CENTER_CLAVE or any(p["clave"] == clave for p in plantillas):
        raise HTTPException(409, detail="Ya existe una plantilla con esa clave")
    _validar_nombre_reusable(body.nombre, clave, slug(body.nombre) or None)

    ahora_ms = int(time.time() * 1000)
    preaprobada = _puede_aprobar_plantillas(sesion)
    nueva = {
        "id": max((p["id"] for p in plantillas), default=0) + 1,
        "clave": clave,
        "nombre": body.nombre.strip(),
        "centro_codigo": body.centro or None,
        "texto": body.texto,
        "area_id": esp_id,
        "encabezado_media_id": media_id,
        "encabezado_texto": encabezado_texto.strip() or None,
        "pie_texto": pie_texto or None,
        "botones": vista["botones"],
        # El nombre del template de Meta se deriva SIEMPRE del nombre de la
        # plantilla (no se acepta uno arbitrario desde el cliente).
        "whatsapp_template": slug(body.nombre) or None,
        "whatsapp_template_lang": (body.whatsapp_template_lang or "").strip() or None,
        "whatsapp_template_categoria": categoria,
        "actualizada": ahora_ms,
        "creado_por": sesion.get("usuario", ""),
        "creada_en": ahora_ms,
        # Aprobación interna previa a Meta: quien puede aprobar nace aprobada
        # y se registra en Meta de inmediato; el resto nace pendiente y SIN
        # template (el cron de Meta la ignora hasta que se apruebe).
        "aprobacion_estado": "aprobada" if preaprobada else "pendiente",
        "aprobada_por": sesion.get("usuario", "") if preaprobada else None,
        "aprobada_en": ahora_ms if preaprobada else None,
        "rechazo_motivo": None,
    }
    if preaprobada:
        nueva = _registrar_template_meta(nueva)
        if media_id and not nueva.get("encabezado_meta_registrado"):
            raise HTTPException(502, detail=nueva.get("whatsapp_template_error") or
                                "No se pudo subir el encabezado a Meta. Revisa el App ID de la clínica.")
    else:
        nueva["whatsapp_template"] = None
        nueva["whatsapp_template_id"] = None
        nueva["whatsapp_template_status"] = None
        nueva["whatsapp_template_error"] = None
    plantillas.append(nueva)
    escribir_plantillas(plantillas)
    # Trazabilidad: queda en la Actividad de quien la creó (Usuarios ->
    # cuenta -> Actividad, filtrado por actor), igual que las acciones sobre
    # cuentas. Acá el "objetivo" es la plantilla, no otra cuenta.
    auditoria_registrar(sesion.get("usuario", ""), "plantilla_creada", nueva["clave"],
                        f"Creó la plantilla «{nueva['nombre']}»" +
                        ("" if preaprobada else " (pendiente de aprobación interna)"))
    return nueva


def actualizar_plantilla(plantilla_id: int, body: PlantillaIn, sesion: dict = Depends(exigir("plantillas_editar"))):
    if not body.nombre.strip() or not body.texto.strip():
        raise HTTPException(400, detail="Nombre y mensaje son obligatorios")
    if len(body.texto) > MAX_TEXTO_PLANTILLA:
        raise HTTPException(400, detail=f"El mensaje supera el limite de {MAX_TEXTO_PLANTILLA} caracteres")

    plantillas = leer_plantillas()
    for p in plantillas:
        if p["id"] == plantilla_id:
            # El aviso se edita en Configuración, no como plantilla de Meta.
            # Esto protege registros antiguos marcados como 'especial'.
            if p.get("especial"):
                raise HTTPException(
                    400,
                    detail="Edita el aviso de call center en Configuración → Respuestas del sistema.",
                )
            if _es_plantilla_protegida(p):
                raise HTTPException(
                    400,
                    detail="La plantilla Hello World es una muestra de Meta: no se puede editar.",
                )
            # Solo el creador edita sus plantillas; admin/dev, cualquiera.
            # (Aprobar/rechazar es otro permiso y va por sus endpoints.)
            if not (_es_privilegiado(sesion) or _es_creador_plantilla(p, sesion)):
                raise HTTPException(
                    403,
                    detail="Solo puedes editar las plantillas que tú creaste.",
                )
            _exigir_plantilla_en_alcance(sesion, p)
            if body.centro and body.centro != p.get("centro_codigo"):
                raise HTTPException(409, detail="No se puede cambiar la WABA de una plantilla existente. Sincronízala desde la otra clínica.")
            categoria = _validar_categoria_template(body.whatsapp_template_categoria)
            if (p.get("whatsapp_template_id") and p.get("whatsapp_template_categoria")
                    and categoria != p["whatsapp_template_categoria"]):
                raise HTTPException(409, detail="La categoría ya está registrada. Crea una plantilla nueva para cambiarla.")
            if "botones" in body.model_fields_set:
                body.botones = _botones_borrador(body.botones, p.get("centro_codigo"), categoria)
            encabezado_crudo = ((body.encabezado_texto if "encabezado_texto" in body.model_fields_set
                                 else p.get("encabezado_texto")) or "")
            encabezado_texto = encabezado_crudo.strip()
            pie_texto = ((body.pie_texto if "pie_texto" in body.model_fields_set
                          else p.get("pie_texto")) or "").strip()
            # El mensaje preparado es una preferencia local del aviso de
            # servicio, no forma parte del botón aprobado por Meta.
            if "botones" in body.model_fields_set and isinstance(body.botones, list):
                anteriores = presentar_plantilla(p)["botones"]
                nuevos = presentar_plantilla({**p, "botones": body.botones})["botones"]
                sin_preparado = lambda filas: [{k: v for k, v in boton.items() if k != "crm_mensaje"}
                                               for boton in filas]
                cambio_preparado = len(nuevos) == len(anteriores) and any(
                    (a.get("crm_mensaje") or "") != (b.get("crm_mensaje") or "")
                    for a, b in zip(anteriores, nuevos))
                solo_preparado = (
                    cambio_preparado and sin_preparado(anteriores) == sin_preparado(nuevos)
                    and body.nombre.strip() == p.get("nombre", "")
                    and body.texto == (p.get("texto") or "")
                    and ((body.whatsapp_template_lang or "").strip() or None) == p.get("whatsapp_template_lang")
                    and body.whatsapp_template_categoria == p.get("whatsapp_template_categoria")
                    and (body.encabezado_media_id if "encabezado_media_id" in body.model_fields_set
                         else p.get("encabezado_media_id")) == p.get("encabezado_media_id")
                    and encabezado_texto == (p.get("encabezado_texto") or "")
                    and pie_texto == (p.get("pie_texto") or "")
                    and ("area_id" not in body.model_fields_set or body.area_id == p.get("area_id"))
                )
                if solo_preparado:
                    for anterior, nuevo in zip(anteriores, nuevos):
                        mensaje = nuevo.get("crm_mensaje") or ""
                        if (mensaje != (anterior.get("crm_mensaje") or "") and
                                (anterior.get("tipo") != "respuesta" or anterior.get("accion") != "interes")):
                            raise HTTPException(400, detail="El mensaje preparado solo corresponde al botón de interés.")
                        if len(mensaje) > 500 or re.search(r"[{}]", mensaje):
                            raise HTTPException(400, detail="El mensaje preparado admite hasta 500 caracteres y no usa variables.")
                    originales = p.get("botones")
                    if isinstance(originales, list) and len(originales) == len(nuevos):
                        actualizados = [dict(boton) for boton in originales]
                        for boton, nuevo in zip(actualizados, nuevos):
                            if nuevo.get("tipo") == "respuesta" and nuevo.get("accion") == "interes":
                                boton["crm_mensaje"] = nuevo.get("crm_mensaje") or ""
                        p["botones"] = actualizados
                    else:
                        p["botones"] = nuevos
                    p["actualizada"] = int(time.time() * 1000)
                    escribir_plantillas(plantillas)
                    return p
            # El área solo organiza la copia local. Cambiarla durante el
            # enfriamiento no requiere validar ni reenviar contenido a Meta.
            solo_area = (
                _aprobacion_plantilla(p) == "aprobada"
                and p.get("whatsapp_template_status") in ESTADOS_TEMPLATE_EDITABLES
                and body.nombre.strip() == p.get("nombre", "")
                and body.texto == (p.get("texto") or "")
                and ((body.whatsapp_template_lang or "").strip() or None)
                    == p.get("whatsapp_template_lang")
                and body.whatsapp_template_categoria == p.get("whatsapp_template_categoria")
                and (body.encabezado_media_id if "encabezado_media_id" in body.model_fields_set
                     else p.get("encabezado_media_id")) == p.get("encabezado_media_id")
                and encabezado_texto == (p.get("encabezado_texto") or "")
                and pie_texto == (p.get("pie_texto") or "")
                and ("botones" not in body.model_fields_set or
                     presentar_plantilla({**p, "botones": body.botones})["botones"]
                     == presentar_plantilla(p)["botones"])
                and "area_id" in body.model_fields_set
                and body.area_id != p.get("area_id")
            )
            if solo_area:
                p["area_id"] = _validar_plantilla_area(sesion, body.area_id)
                p["actualizada"] = int(time.time() * 1000)
                escribir_plantillas(plantillas)
                return p
            media_solicitada = (body.encabezado_media_id
                               if "encabezado_media_id" in body.model_fields_set
                               else p.get("encabezado_media_id"))
            media_id = _validar_media_plantilla(media_solicitada, sesion, p)
            revision_borrador = {**p, "texto": body.texto, "encabezado_media_id": media_id,
                                "encabezado_texto": encabezado_crudo, "pie_texto": pie_texto}
            if (media_id != p.get("encabezado_media_id") or
                    encabezado_texto != (p.get("encabezado_texto") or "")):
                revision_borrador["whatsapp_header_format"] = None
            if "botones" in body.model_fields_set:
                revision_borrador["botones"] = body.botones
            vista = _exigir_revision_valida(revision_borrador, body.ejemplos)
            _validar_botones_obligatorios(vista["botones"], body.texto, categoria)
            if _aprobacion_plantilla(p) != "aprobada":
                # Pendiente/rechazada: aún no existe en Meta. Si la edita su
                # creador y estaba rechazada, vuelve a pendiente (pide revisión
                # de nuevo).
                if body.nombre.strip() != p.get("nombre", ""):
                    raise HTTPException(
                        400,
                        detail="El nombre de la plantilla no se puede cambiar. Elimínala y crea una nueva.",
                    )
                area_id_nueva = _validar_plantilla_area(sesion, body.area_id)
                lang_nuevo = (body.whatsapp_template_lang or "").strip() or None
                hubo_cambio = (
                    body.texto != (p.get("texto") or "")
                    or area_id_nueva != p.get("area_id")
                    or lang_nuevo != p.get("whatsapp_template_lang")
                    or categoria != p.get("whatsapp_template_categoria")
                    or media_id != p.get("encabezado_media_id")
                    or encabezado_texto != (p.get("encabezado_texto") or "")
                    or pie_texto != (p.get("pie_texto") or "")
                    or vista["botones"] != presentar_plantilla(p)["botones"]
                )
                if _aprobacion_plantilla(p) == "rechazada" and not hubo_cambio:
                    raise HTTPException(
                        400,
                        detail="Debes modificar y guardar la plantilla antes de volver a aprobarla.",
                    )
                p["texto"] = body.texto
                p["area_id"] = area_id_nueva
                p["whatsapp_template_lang"] = lang_nuevo
                p["whatsapp_template_categoria"] = categoria
                p["encabezado_media_id"] = media_id
                p["encabezado_texto"] = encabezado_texto or None
                p["pie_texto"] = pie_texto or None
                p["botones"] = vista["botones"]
                p["actualizada"] = int(time.time() * 1000)
                if _aprobacion_plantilla(p) == "rechazada":
                    p["aprobacion_estado"] = "pendiente"
                    p["rechazo_motivo"] = None
                escribir_plantillas(plantillas)
                return p
            # Mientras esté pendiente de revisión en Meta la plantilla queda de
            # solo lectura (ver también DELETE y el envío); aprobada o
            # rechazada sí se puede editar (una rechazada, para corregirla).
            if p.get("whatsapp_template_status") not in ESTADOS_TEMPLATE_EDITABLES:
                raise HTTPException(
                    400,
                    detail="Esta plantilla todavía está pendiente de revisión en Meta: no se puede "
                           "editar hasta que se apruebe o sea rechazada.",
                )
            # Meta solo permite editar un template una vez cada 24h. Se avisa
            # antes de intentarlo en vez de dejar que falle allá.
            ultima_edicion = p.get("ultima_edicion")
            if ultima_edicion:
                transcurrido_ms = int(time.time() * 1000) - ultima_edicion
                restante_ms = 24 * 3600 * 1000 - transcurrido_ms
                if restante_ms > 0:
                    horas_restantes = math.ceil(restante_ms / 3600000)
                    raise HTTPException(
                        400,
                        detail=f"Esta plantilla se editó hace menos de 24 horas (Meta solo permite "
                               f"editar un template una vez al día): se podrá editar de nuevo en "
                               f"{horas_restantes} hora{'s' if horas_restantes != 1 else ''}.",
                    )
            # El nombre es permanente: una vez creada la plantilla no se puede
            # cambiar (solo eliminándola). La clave interna se deriva del nombre
            # al crear y quedaría desincronizada si se editara.
            if body.nombre.strip() != p.get("nombre", ""):
                raise HTTPException(
                    400,
                    detail="El nombre de la plantilla no se puede cambiar. Elimínala y crea una nueva.",
                )

            nombre_template_anterior = p.get("whatsapp_template")
            lang_anterior = p.get("whatsapp_template_lang")
            template_id_anterior = p.get("whatsapp_template_id")

            # El área es un valor local: cambiarla no toca Meta ni activa el
            # enfriamiento de 24 h (solo cuentan texto, idioma y categoría).
            nueva_lang = (body.whatsapp_template_lang or "").strip() or None
            meta_cambio = (
                body.texto != (p.get("texto") or "")
                or nueva_lang != p.get("whatsapp_template_lang")
                or categoria != p.get("whatsapp_template_categoria")
                or media_id != p.get("encabezado_media_id")
                or encabezado_texto != (p.get("encabezado_texto") or "")
                or pie_texto != (p.get("pie_texto") or "")
                or vista["botones"] != presentar_plantilla(p)["botones"]
            )
            p["texto"] = body.texto
            p["area_id"] = _validar_plantilla_area(sesion, body.area_id)
            p["whatsapp_template"] = p.get("whatsapp_template") or (slug(p.get("nombre", "")) or None)
            p["whatsapp_template_lang"] = nueva_lang
            p["whatsapp_template_categoria"] = categoria
            p["encabezado_media_id"] = media_id
            p["encabezado_texto"] = encabezado_texto or None
            p["pie_texto"] = pie_texto or None
            p["botones"] = vista["botones"]
            p["actualizada"] = int(time.time() * 1000)
            if meta_cambio:
                p = _registrar_template_meta(p, nombre_template_anterior, lang_anterior, template_id_anterior)
                if p.get("whatsapp_template_status"):
                    p["ultima_edicion"] = p["actualizada"]
            escribir_plantillas(plantillas)
            return p

    raise HTTPException(404, detail="Plantilla no encontrada")


def eliminar_plantilla(plantilla_id: int, sesion: dict = Depends(exigir("plantillas_eliminar"))):
    plantillas = leer_plantillas()
    objetivo = next((p for p in plantillas if p["id"] == plantilla_id), None)
    if objetivo is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if objetivo.get("especial"):
        raise HTTPException(
            400,
            detail="El mensaje de call center no se puede eliminar desde acá.",
        )
    if _es_plantilla_protegida(objetivo):
        raise HTTPException(
            400,
            detail="La plantilla Hello World es una muestra de Meta: no se puede eliminar.",
        )
    # Solo el creador elimina las suyas; admin/dev, cualquiera.
    if not (_es_privilegiado(sesion) or _es_creador_plantilla(objetivo, sesion)):
        raise HTTPException(
            403,
            detail="Solo puedes eliminar las plantillas que tú creaste.",
        )
    _exigir_plantilla_en_alcance(sesion, objetivo)
    if _aprobacion_plantilla(objetivo) != "aprobada":
        # Sin template en Meta: se borra directo (su nombre nunca llegó a
        # Meta, así que no entra en la cuarentena de 30 días).
        escribir_plantillas([p for p in plantillas if p["id"] != plantilla_id])
        auditoria_registrar(sesion.get("usuario", ""), "plantilla_eliminada", objetivo.get("clave", ""),
                            f"Eliminó la plantilla pendiente «{objetivo.get('nombre', '')}»")
        return {"ok": True, "meta_borrado": False, "meta_advertencia": None}
    if _registro_meta_fallido(objetivo):
        # El fallo ocurrió antes de obtener un template en Meta: borrar solo
        # la copia local, sin cuarentena del nombre ni solicitud DELETE remota.
        escribir_plantillas([p for p in plantillas if p["id"] != plantilla_id])
        auditoria_registrar(sesion.get("usuario", ""), "plantilla_eliminada",
                            objetivo.get("clave", ""),
                            f"Eliminó el registro local fallido «{objetivo.get('nombre', '')}»")
        return {"ok": True, "meta_borrado": False, "meta_advertencia": None}
    if objetivo.get("whatsapp_template_status") not in ESTADOS_TEMPLATE_EDITABLES:
        raise HTTPException(
            400,
            detail="Esta plantilla todavía está pendiente de revisión en Meta: no se puede "
                   "eliminar hasta que se apruebe o sea rechazada.",
        )

    # Borra también el template en Meta. Si Meta falla, se avisa pero la
    # plantilla local se elimina igual (no dejamos algo a medias en el sistema).
    aviso_meta = None
    borrado_meta = False
    nombre_template = (objetivo.get("whatsapp_template") or "").strip()
    if nombre_template:
        try:
            res = _servicio_plantilla(objetivo).eliminar_template_meta(
                nombre_template, objetivo.get("whatsapp_template_id"),
            )
        except Exception as e:
            log_error(f"eliminar_plantilla({plantilla_id}): fallo borrando en Meta", e)
            res = {"ok": False, "error": str(e)}
        if res.get("ok"):
            borrado_meta = True
        else:
            aviso_meta = res.get("error") or "No se pudo borrar el template en Meta."

    escribir_plantillas([p for p in plantillas if p["id"] != plantilla_id])
    # El nombre entra en cuarentena de 30 días (política de Meta), haya o no
    # podido borrarse el template allá.
    _registrar_eliminada(objetivo.get("nombre", ""), objetivo.get("clave", ""),
                         objetivo.get("whatsapp_template"))
    return {"ok": True, "meta_borrado": borrado_meta, "meta_advertencia": aviso_meta}


def _exigir_aprobador(sesion: dict = Depends(sesion_actual)) -> dict:
    """Aprobación interna de plantillas: admin, desarrollador o supervisor."""
    if not _puede_aprobar_plantillas(sesion):
        raise HTTPException(403, detail="Solo un administrador o supervisor puede aprobar plantillas.")
    return sesion


def aprobar_plantilla(plantilla_id: int, sesion: dict = Depends(_exigir_aprobador)):
    """Aprueba una plantilla pendiente y la registra en Meta. Idempotente: si
    ya estaba aprobada, la devuelve tal cual."""
    plantillas = leer_plantillas()
    p = next((x for x in plantillas if x["id"] == plantilla_id), None)
    if p is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if p.get("especial"):
        raise HTTPException(400, detail="El mensaje de call center no necesita aprobación.")
    if _aprobacion_plantilla(p) == "rechazada":
        raise HTTPException(
            400,
            detail="Debes modificar y guardar la plantilla antes de volver a aprobarla.",
        )
    if _aprobacion_plantilla(p) == "aprobada":
        return p
    p["aprobacion_estado"] = "aprobada"
    p["aprobada_por"] = sesion.get("usuario", "")
    p["aprobada_en"] = int(time.time() * 1000)
    p["rechazo_motivo"] = None
    p = _registrar_template_meta(p)
    escribir_plantillas(plantillas)
    auditoria_registrar(sesion.get("usuario", ""), "plantilla_aprobada", p.get("clave", ""),
                        f"Aprobó la plantilla «{p.get('nombre', '')}» (ahora va a Meta)")
    return p


def rechazar_plantilla(plantilla_id: int, body: RechazoPlantillaIn, sesion: dict = Depends(_exigir_aprobador)):
    """Rechaza una plantilla pendiente (no va a Meta). Su creador puede
    corregirla: al editarla vuelve a pendiente."""
    plantillas = leer_plantillas()
    p = next((x for x in plantillas if x["id"] == plantilla_id), None)
    if p is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if p.get("especial"):
        raise HTTPException(400, detail="El mensaje de call center no necesita aprobación.")
    if _aprobacion_plantilla(p) == "aprobada":
        raise HTTPException(409, detail="Ya está aprobada y en Meta: elimínala si no corresponde.")
    p["aprobacion_estado"] = "rechazada"
    p["rechazo_motivo"] = (body.motivo or "").strip()[:255] or None
    p["actualizada"] = int(time.time() * 1000)
    escribir_plantillas(plantillas)
    auditoria_registrar(sesion.get("usuario", ""), "plantilla_rechazada", p.get("clave", ""),
                        f"Rechazó la plantilla «{p.get('nombre', '')}»" +
                        (f": {p['rechazo_motivo']}" if p["rechazo_motivo"] else ""))
    return p


# --- Registro de respuestas de call center (solo lectura) ----------------------
# El aviso se edita en Configuración → Respuestas del sistema;
# el historial de sus envíos se consulta aquí.

def _estado_entrega_derivacion(estado: str, aviso_id: str | None,
                               estado_whatsapp: str | None) -> str | None:
    if estado != "notificado":
        return None
    if not aviso_id:
        return "sin_confirmacion"
    return {"sent": "aceptado", "delivered": "entregado", "read": "leido",
            "failed": "no_entregado"}.get(estado_whatsapp, "aceptado")


def obtener_call_center_log(sesion: dict = Depends(exigir("call_center_registro"))):
    """Últimas respuestas enviadas a pacientes interesados, con el número de
    call center asignado a cada una, y el contador de usos por número.
    Permiso propio: `call_center_registro` (admin/dev lo tienen de forma implícita).
    No privilegiados: filas y contadores solo de sus áreas asignadas."""
    entradas = []
    contadores = {}
    derivaciones = []
    try:
        configuracion = config_all()
        nombres_clinicas = catalogo_centros(configuracion, incluir_inactivas=True)
        clinicas_por_numero = {}
        for canal in listar_canales(configuracion, incluir_inactivas=True):
            numero = re.sub(r"\D", "", canal.get("crmPhoneNumber") or "")
            if numero:
                clinicas_por_numero.setdefault(numero, set()).add(canal["nombre"])

        def clinica_del_numero(numero):
            nombres = clinicas_por_numero.get(re.sub(r"\D", "", numero or ""), set())
            return next(iter(nombres)) if len(nombres) == 1 else None

        filtro_area, args = "", ()
        if not _es_privilegiado(sesion):
            permitidas = {e["nombre_tabla_base"]
                          for e in servicio_areas.listar_areas()
                          if e["id"] in set(sesion.get("area_ids") or [])}
            if not permitidas:
                return {"entradas": [], "contadores": {}}
            args = tuple(sorted(permitidas))
            placeholders = ", ".join("%s" for _ in args)
            filtro_area = f"base_datos IN ({placeholders})"
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT id, paciente_id, nombre_paciente, numero_paciente, numero_call_center,"
                " plantilla_clave, automatico, estado, descripcion_error, base_datos,"
                " vista_mensaje, fecha_hora"
                " FROM call_center_log"
                + (f" WHERE {filtro_area}" if filtro_area else "")
                + " ORDER BY id DESC LIMIT 200",
                args or None,
            )
            filas = cur.fetchall()
            cur.execute(
                "SELECT numero_call_center AS n, COUNT(*) AS c FROM call_center_log"
                " WHERE estado = 'enviado'"
                + (f" AND {filtro_area}" if filtro_area else "")
                + " GROUP BY numero_call_center ORDER BY c DESC, n",
                args or None,
            )
            contadores = {r["n"]: int(r["c"] or 0) for r in cur.fetchall() if r["n"]}
            puede_ver_datos = tiene_permiso(sesion, "pacientes_ver_datos")
            for r in filas:
                r["fecha"] = r.pop("fecha_hora").strftime("%d-%m-%Y %H:%M")
                r["automatico"] = bool(r["automatico"])
                r["clinica_nombre"] = clinica_del_numero(r.get("numero_call_center"))
                vista = r.pop("vista_mensaje", None)
                try:
                    r["vista_mensaje"] = json.loads(vista) if puede_ver_datos and vista else None
                except (TypeError, ValueError):
                    r["vista_mensaje"] = None
                if not puede_ver_datos:
                    r["nombre_paciente"] = _iniciales_paciente(r.get("nombre_paciente"))
                    r["numero_paciente"] = _telefono_paciente_oculto(r.get("numero_paciente"))
                    r["descripcion_error"] = None
                entradas.append(r)
            cur.execute(
                "SELECT d.id, d.paciente_id, d.telefono, d.mensaje_original, d.motivos, d.estado,"
                " d.numero_call_center, d.centro_codigo, d.base_datos, d.creado, d.aviso_id,"
                " (SELECT le.estado_whatsapp FROM log_envios le"
                " WHERE d.aviso_id IS NOT NULL AND d.wa_phone_id IS NOT NULL"
                " AND BINARY le.whatsapp_message_id=BINARY d.aviso_id"
                " AND BINARY le.wa_phone_id=BINARY d.wa_phone_id"
                " ORDER BY le.id DESC LIMIT 1) AS estado_whatsapp"
                " FROM call_center_derivaciones d"
                + (f" WHERE {filtro_area}" if filtro_area else "")
                + " ORDER BY id DESC LIMIT 100", args or None)
            solicitudes = list(cur.fetchall())
            if _es_privilegiado(sesion):
                # Las citas no pertenecen a áreas. Leer sus interacciones sin
                # crear una segunda derivación ni habilitar reintentos genéricos.
                cur.execute(
                    "SELECT -i.cita_id AS id, r.paciente_telefono_normalizado AS telefono,"
                    " i.texto AS mensaje_original, 'Consulta de reagendamiento' AS motivos,"
                    " CASE i.respuesta_estado WHEN 'ENVIADO' THEN 'notificado'"
                    " WHEN 'ERROR' THEN 'error' WHEN 'OMITIDO' THEN 'finalizado'"
                    " ELSE 'pendiente' END AS estado, r.centro_codigo,"
                    " 'paciente_reagendar' AS base_datos, i.creado_en AS creado,"
                    " i.respuesta_id AS aviso_id,"
                    " (SELECT le.estado_whatsapp FROM log_envios le"
                    " WHERE le.whatsapp_message_id=i.respuesta_id"
                    " AND BINARY le.whatsapp_message_id=BINARY i.respuesta_id"
                    " AND le.wa_phone_id=r.whatsapp_phone_number_id"
                    " AND le.numero_telefono=r.paciente_telefono_normalizado"
                    " ORDER BY le.id DESC LIMIT 1) AS estado_whatsapp"
                    " FROM reagendar_interacciones i JOIN paciente_reagendar r ON r.id=i.cita_id"
                    " WHERE i.accion='CONSULTA' ORDER BY i.creado_en DESC LIMIT 100")
                solicitudes.extend(cur.fetchall())
                solicitudes.sort(key=lambda fila: fila["creado"], reverse=True)
                solicitudes = solicitudes[:100]
            for d in solicitudes:
                derivaciones.append({
                    "id": d["id"], "motivos": d["motivos"].split(","),
                    "estado": d["estado"], "numero_call_center": d.get("numero_call_center"),
                    "estado_entrega": _estado_entrega_derivacion(
                        d["estado"], d.get("aviso_id"), d.get("estado_whatsapp")),
                    "clinica_nombre": nombres_clinicas.get(d.get("centro_codigo"))
                    or clinica_del_numero(d.get("numero_call_center")),
                    "base_datos": d.get("base_datos"),
                    "fecha": d["creado"].strftime("%d-%m-%Y %H:%M"),
                    "telefono": d["telefono"] if puede_ver_datos else _telefono_paciente_oculto(d["telefono"]),
                    "mensaje": d["mensaje_original"] if puede_ver_datos else "Consulta protegida: requiere permiso para ver datos de pacientes.",
                    "puede_reintentar": d.get("base_datos") != "paciente_reagendar"
                    and puede_ver_datos and tiene_permiso(sesion, "call_center_reintentar")
                    and d["estado"] == "error",
                })
    except Exception as e:
        log_error("obtener_call_center_log", e)
        raise HTTPException(503, detail="No se pudo cargar el historial de call center.")
    return {"entradas": entradas, "contadores": contadores,
            "clinicas_por_numero": {numero: next(iter(nombres))
                                    for numero, nombres in clinicas_por_numero.items()
                                    if len(nombres) == 1},
            "derivaciones": derivaciones}


def reintentar_derivacion_call_center(
        derivacion_id: int, sesion: dict = Depends(exigir("call_center_reintentar"))):
    """Recupera un aviso fallido dentro del área autorizada."""
    if not tiene_permiso(sesion, "call_center_registro"):
        raise HTTPException(403, detail="No tienes permiso para ver el registro de call center.")
    if not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para ver datos de pacientes.")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT paciente_id, base_datos, estado FROM call_center_derivaciones"
                    " WHERE id = %s FOR UPDATE", (derivacion_id,))
        fila = cur.fetchone()
        if not fila:
            raise HTTPException(404, detail="Derivación no encontrada.")
        if not _es_privilegiado(sesion):
            permitidas = {e["nombre_tabla_base"] for e in servicio_areas.listar_areas()
                          if e["id"] in set(sesion.get("area_ids") or [])}
            if fila.get("base_datos") not in permitidas:
                raise HTTPException(403, detail="No tienes acceso a esta área.")
        if fila["estado"] != "error":
            raise HTTPException(409, detail="Solo se pueden reintentar derivaciones con error.")
        cur.execute("UPDATE call_center_derivaciones SET estado = 'pendiente'"
                    " WHERE id = %s", (derivacion_id,))
        conn.commit()
    try:
        auditoria_registrar(sesion.get("usuario", ""), "call_center_derivacion_reintentada",
                            str(derivacion_id), "Reintentó el aviso de derivación al call center")
    except Exception as e:
        log_error("auditar reintento de derivación", e)
    timer = threading.Timer(0, _enviar_derivacion_consulta, args=(derivacion_id,))
    timer.daemon = True
    timer.start()
    return {"ok": True}


def _leer_config_legacy(ambiente: str | None = None) -> dict:
    # Vista mínima de la config que necesitan las pantallas y el motor de envío.
    # Los secretos y el resto de claves se ven solo en /api/configuracion/todo.
    cfg = config_all()
    ent = entorno_valido(ambiente)
    clave_numeros = "numeros_prueba_dev" if ent == "desarrollo" else "numeros_prueba_prod"

    def lista(valor: str) -> list:
        return [n.strip() for n in (valor or "").split(",") if n.strip()]

    try:
        intervalo = int(cfg.get("intervalo_ms") or 1000)
    except (TypeError, ValueError):
        intervalo = 1000
    try:
        badge_aprobada_min = int(cfg.get("plantillas_badge_aprobada_minutos") or 10)
    except (TypeError, ValueError):
        badge_aprobada_min = 10

    return {
        "entorno": ent,
        "base_datos": nombre_base(ent),
        "numeros_autorizados": lista(cfg.get(clave_numeros)),
        "metodo_envio": cfg.get("metodo_envio") or "simulado",
        "intervalo_ms": intervalo,
        "plantillas_badge_aprobada_minutos": badge_aprobada_min,
    }


def obtener_configuracion(ambiente: str | None = Query(None),
                          sesion: dict = Depends(sesion_actual)):
    try:
        valores = leer_config(ambiente)
        cfg_apps = config_all(refresh=True)
        valores["progreso_segundos"] = limites.valor(cfg_apps, "progreso_segundos")
        valores["app_id_meta_por_clinica"] = {
            codigo: bool(app_id_centro(codigo, cfg_apps))
            for codigo in catalogo_centros(cfg_apps)
        }
        if valores.get("entorno") == "desarrollo" and not _es_privilegiado(sesion):
            valores.pop("numeros_autorizados", None)
        return valores
    except ValueError as e:
        raise HTTPException(400, detail=str(e))


def actualizar_configuracion(body: ConfigIn, sesion: dict = Depends(solo_dev)):
    cambios: dict[str, str] = {}

    if body.entorno is not None:
        if body.entorno not in ("desarrollo", "produccion"):
            raise HTTPException(400, detail="Entorno inválido")
        cambios["entorno"] = body.entorno

    if body.metodo_envio is not None:
        if body.metodo_envio not in ("simulado", "api_oficial"):
            raise HTTPException(400, detail="Método de envío inválido")
        cambios["metodo_envio"] = body.metodo_envio

    if body.numeros_prueba_dev is not None:
        cambios["numeros_prueba_dev"] = ",".join(n.strip() for n in body.numeros_prueba_dev if n.strip())

    if body.numeros_prueba_prod is not None:
        cambios["numeros_prueba_prod"] = ",".join(n.strip() for n in body.numeros_prueba_prod if n.strip())

    if body.intervalo_ms is not None:
        cambios["intervalo_ms"] = str(max(0, int(body.intervalo_ms)))

    if body.smtp_port is not None:
        cambios["smtp_port"] = str(max(1, int(body.smtp_port)))

    if body.smtp_tls is not None:
        cambios["smtp_tls"] = "true" if body.smtp_tls else "false"

    # Resto de claves de texto: se guardan tal cual (recortando espacios).
    _texto = {
        "url_base": body.url_base,
        "smtp_host": body.smtp_host,
        "smtp_user": body.smtp_user,
        "smtp_pass": body.smtp_pass,
        "correo_emisor": body.correo_emisor,
        "correo_destino": body.correo_destino,
        "wa_token": body.wa_token,
        "wa_verify_token": body.wa_verify_token,
        "wa_app_secret": body.wa_app_secret,
        "wa_template_nombre": body.wa_template_nombre,
        "wa_template_lang": body.wa_template_lang,
        "wa_webhook_path": body.wa_webhook_path,
        "wa_graph_version": body.wa_graph_version,
    }
    for clave, valor in _texto.items():
        if valor is not None:
            cambios[clave] = valor.strip()

    if cambios:
        config_set(cambios)

    return leer_config()


# ---------------------------------------------------------------------------
#  Página de Configuración (solo admin): ver y editar TODAS las claves.
# ---------------------------------------------------------------------------
_CONFIG_SECCIONES = [
    limites.SECCION,
    {
        "id": "app", "titulo": "Aplicación", "icono": "fa-sliders",
        "campos": [
            {"clave": "entorno", "etiqueta": "Entorno activo", "tipo": "select",
             "opciones": ["desarrollo", "produccion"],
             "ayuda": "En «desarrollo» los envíos masivos se bloquean y solo salen a los números de prueba."},
            {"clave": "metodo_envio", "etiqueta": "Método de envío", "tipo": "select",
             "opciones": ["simulado", "api_oficial"],
             "ayuda": "«simulado» no manda nada real; «api_oficial» usa la WhatsApp Cloud API de Meta."},
            {"clave": "intervalo_ms", "etiqueta": "Intervalo entre mensajes (ms)", "tipo": "number",
             "ayuda": "Solo aplica al motor simulado. La API oficial usa el presupuesto compartido del centro."},
            {"clave": "numeros_prueba_dev", "etiqueta": "Números de prueba · desarrollo", "tipo": "text",
             "ayuda": "Separados por coma. En entorno de desarrollo solo se envía a estos."},
            {"clave": "numeros_prueba_prod", "etiqueta": "Números de prueba · producción", "tipo": "text",
             "ayuda": "Separados por coma."},
            {"clave": "sesion_expira_horas", "etiqueta": "Sesión inactiva · horas para expirar", "tipo": "number",
             "ayuda": "Una sesión se cierra sola si pasa este tiempo sin que la cuenta haga ninguna "
                      "acción en la app; cada acción renueva el plazo. 0 = las sesiones no expiran."},
        ],
    },
    {
        "id": "url", "titulo": "URL pública", "icono": "fa-link",
        "campos": [
            {"clave": "url_base", "etiqueta": "URL base del servidor", "tipo": "text",
             "ayuda": "Dominio público (ngrok o servidor) que se usa en los links del correo y del webhook. Ej: https://mi-dominio.com"},
        ],
    },
    {
        "id": "reagendar", "titulo": "Citas atendidas · integración CSV", "icono": "fa-calendar-check",
        "campos": [
            {"clave": "reagendar_cors_origen", "etiqueta": "Origen web autorizado para importar CSV", "tipo": "text",
             "ayuda": "Origen exacto del CRM que sube archivos desde el navegador; sin barra final. "
                      "Por defecto: https://clientes.crmaxion.cl. El token de integración sigue siendo obligatorio."},
            {"clave": "reagendar_envio_activo", "etiqueta": "Procesar envíos de citas atendidas", "tipo": "bool",
             "ayuda": "Apagado inicialmente. El origen debe enviar solo pacientes autorizados y conservar esa evidencia. SNW exige Producción, api_oficial y plantilla aprobada de la clínica."},
            {"clave": "reagendar_plantillas_json", "etiqueta": "Plantilla de reagendamiento por clínica", "tipo": "textarea",
             "ayuda": "Selecciona una plantilla aprobada para cada clínica. También puedes crear un borrador desde aquí; no se enviará hasta que lo aprueben SNW y Meta."},
            {"clave": "reagendar_clinicas_ids", "etiqueta": "IDs de Reservo por clínica", "tipo": "textarea",
             "ayuda": "Opcional. Asocia cada ID externo a una clínica de SNW. Si el ID contradice al nombre recibido, el registro queda para revisión."},
        ],
    },
    {
        "id": "correo", "titulo": "Correo / SMTP", "icono": "fa-envelope",
        "campos": [
            {"clave": "smtp_host", "etiqueta": "Servidor SMTP", "tipo": "text"},
            {"clave": "smtp_port", "etiqueta": "Puerto", "tipo": "number"},
            {"clave": "smtp_user", "etiqueta": "Usuario", "tipo": "text"},
            {"clave": "smtp_pass", "etiqueta": "Contraseña", "tipo": "password"},
            {"clave": "smtp_tls", "etiqueta": "Usar TLS / STARTTLS", "tipo": "bool"},
            {"clave": "correo_emisor", "etiqueta": "Correo emisor (From)", "tipo": "text"},
            {"clave": "correo_destino", "etiqueta": "Correo del supervisor (confirmaciones)", "tipo": "text"},
        ],
    },
    {
        "id": "whatsapp", "titulo": "WhatsApp · Meta Cloud API", "icono": "fa-whatsapp", "marca": True,
        "campos": [
            {"clave": "wa_verify_token", "etiqueta": "Verify token del webhook global (compatibilidad)", "tipo": "password"},
            {"clave": "wa_app_secret", "etiqueta": "App Secret global de Meta", "tipo": "password",
             "ayuda": "Respaldo de firma para webhooks de clínicas sin App Secret propio y para la URL antigua."},
            {"clave": "wa_webhook_path", "etiqueta": "Ruta del webhook", "tipo": "text",
             "ayuda": "Se concatena a la URL base. Debe empezar con «/». Ej: /api/whatsapp/webhook"},
            {"tipo": "derivado", "etiqueta": "URL del webhook (para pegar en Meta)",
             "formula": ["url_base", "wa_webhook_path"],
             "ayuda": "URL base del servidor + ruta del webhook. Cópiala y pégala en el panel de "
                      "Webhooks de Meta; si cambia (nueva URL de servidor), hay que actualizarla allí.",
             "enlace": {
                 "url": "https://developers.facebook.com/apps/",
                 "texto": "Abrir Webhooks en Meta",
             }},
            {"clave": "wa_template_nombre", "etiqueta": "Template por defecto", "tipo": "text"},
            {"clave": "wa_template_lang", "etiqueta": "Idioma del template", "tipo": "text"},
            {"clave": "wa_graph_version", "etiqueta": "Versión de Graph API", "tipo": "text",
             "ayuda": "Ej: v26.0"},
            {"clave": "wa_moneda", "etiqueta": "Moneda de facturación", "tipo": "text",
             "ayuda": "Se autodetecta al pulsar «Actualizar tarifas» en Estadísticas. Ej: CLP, USD."},
            {"clave": "plantillas_revision_minutos", "etiqueta": "Revisar plantillas pendientes cada (min)", "tipo": "number",
             "ayuda": "Cada cuántos minutos se consulta en Meta el estado de las plantillas que "
                      "todavía no están aprobadas, para detectar la aprobación o el rechazo solas, "
                      "sin tener que consultarlo a mano. 0 = desactivado."},
            {"clave": "plantillas_badge_aprobada_minutos", "etiqueta": "Aviso «Aprobada recientemente» (min)", "tipo": "number",
             "ayuda": "Cuánto tiempo se muestra el aviso «✨ Aprobada recientemente» en la lista y el "
                      "editor de plantillas después de detectar la aprobación. 0 = no mostrarlo nunca."},
            {"clave": "wa_rate_limit_activo", "etiqueta": "Frenar envíos al acercarse al límite de Meta", "tipo": "bool",
             "ayuda": "Lee el consumo de cuota que Meta informa en cada respuesta y espera antes de "
                      "seguir enviando. Un error 429 de Meta se respeta aunque esto esté apagado."},
            {"clave": "wa_rate_limit_umbral_pct", "etiqueta": "Umbral de cuota para empezar a esperar (%)", "tipo": "number",
             "ayuda": "Por debajo de este porcentaje de uso no se añade ninguna espera. Ej: 80."},
            {"clave": "wa_rate_limit_pausa_max_s", "etiqueta": "Espera máxima entre mensajes (s)", "tipo": "number",
             "ayuda": "Espera que se aplica cuando la cuota llega al 100 %. Entre el umbral y el 100 % "
                      "se interpola."},
            {"clave": "wa_rate_limit_espera_defecto_s", "etiqueta": "Espera tras un 429 sin dato (s)", "tipo": "number",
             "ayuda": "Cuando Meta responde «límite alcanzado» pero no dice cuánto falta para "
                      "recuperar el acceso."},
            {"clave": "wa_rate_limit_reintentos", "etiqueta": "Reintentos por llamada tras un 429", "tipo": "number",
             "ayuda": "Cuántas veces se reintenta una misma llamada (esperando lo que indique Meta) "
                      "antes de darla por fallida."},
            {"clave": "wa_dispatch_pair_seconds", "etiqueta": "Espera por paciente y número (s)", "tipo": "number",
             "ayuda": "Separación mínima entre mensajes del mismo centro al mismo paciente. Inicial: 6 s."},
            {"clave": "wa_dispatch_reserved_percent", "etiqueta": "Capacidad reservada (%)", "tipo": "number",
             "ayuda": "Margen para respuestas y otros mensajes; el máximo masivo nunca usa el 100 %."},
            {"clave": "wa_dispatch_max_retries", "etiqueta": "Reintentos por saturación", "tipo": "number"},
            {"clave": "wa_dispatch_backoff_base_seconds", "etiqueta": "Espera inicial de reintento (s)", "tipo": "number"},
            {"clave": "wa_dispatch_backoff_max_seconds", "etiqueta": "Espera máxima de reintento (s)", "tipo": "number"},
            {"clave": "wa_messaging_limit_24h", "etiqueta": "Messaging limit · usuarios únicos / 24 h", "tipo": "number",
             "ayuda": "Límite de Meta: usuarios únicos a los que el negocio puede escribir en una "
                      "ventana móvil de 24 h (250, 1000, 2000, 10000, 100000). Al alcanzarlo se bloquean "
                      "los envíos masivos en producción. 0 = ilimitado (sin control)."},
        ],
    },
    {
        "id": "ia", "titulo": "Asistente de plantillas · Groq", "icono": "fa-wand-magic-sparkles",
        "campos": [
            {"clave": "groq_api_key", "etiqueta": "Clave API de Groq", "tipo": "password",
             "ayuda": "Solo desarrolladores. Se guarda en la tabla configuracion y puede editarse aquí."},
            {"clave": "groq_limite_hora", "etiqueta": "Borradores por usuario y hora", "tipo": "number",
             "ayuda": "Máximo por cuenta para controlar el uso de Groq (1 a 100)."},
        ],
    },
    {
        "id": "call_center", "titulo": "Call center", "icono": "fa-headset",
        "campos": [
            {"clave": "call_center_patrones_consulta", "etiqueta": "Patrones de consulta (JSON)", "tipo": "textarea",
             "ayuda": "Usa una frase por línea en el editor sencillo o marca «Pegar JSON». Se validan antes de activarse; no incluyas datos de pacientes."},
            {"clave": "call_center_patrones_bot", "etiqueta": "Patrones de bots", "tipo": "textarea",
             "ayuda": "Agrega un mensaje automático completo por línea o usa «Pegar JSON». SNW compara el mensaje completo sin distinguir tildes, mayúsculas ni signos. Omite los datos de pacientes."},
        ],
    },
]

for _codigo_reservo, _nombre_reservo in RESERVO_CLINICAS.items():
    _CONFIG_SECCIONES.append({
        "id": f"reservo_{_codigo_reservo.lower()}",
        "titulo": f"Reservo · {_nombre_reservo}",
        "icono": "fa-hospital",
        "campos": [
            {"clave": clave_token_reservo(_codigo_reservo),
             "etiqueta": "Token API de Reservo", "tipo": "password",
             "ayuda": "El indicador confirma que el token está guardado. Usa Probar conexión para comprobar que Reservo lo acepta. Deja el campo vacío para conservarlo."},
            {"clave": clave_estado_atendido_reservo(_codigo_reservo),
             "etiqueta": "Código de estado «Atendido»", "tipo": "text",
             "ayuda": "Pega el estado.codigo de una cita que hayas confirmado como atendida en Reservo. No uses códigos de pago ni supongas un valor."},
            {"clave": clave_estado_verificado_reservo(_codigo_reservo),
             "etiqueta": "Confirmo que verifiqué el código en una cita real atendida", "tipo": "bool",
             "ayuda": "La sincronización queda bloqueada hasta guardar el código y activar esta confirmación."},
            {"clave": recuperacion_pacientes.clave_cobertura(_codigo_reservo), "tipo": "bool",
             "etiqueta": "Cobertura histórica de Reservo verificada",
             "ayuda": "Activa solo si confirmaste que el token cubre todas las sedes requeridas, el historial solicitado y la paginación completa."},
            {"tipo": "accion_reservo", "codigo": _codigo_reservo,
             "etiqueta": "Probar conexión", "icono": "fa-plug",
             "ayuda": "Consulta una página de la fecha indicada (o de hoy si se deja vacía). No guarda pacientes; muestra estados y nombres de tratamientos observados."},
        ],
    })

_CONFIG_ENUM = {
    "entorno": ("desarrollo", "produccion"),
    "metodo_envio": ("simulado", "api_oficial"),
}

def _seccion_centro(codigo: str, nombre: str, *, activa: bool = True) -> dict:
    numero, identificador = claves_centro(codigo)
    return {
        "id": f"centro_{codigo.lower()}", "titulo": f"WhatsApp · {nombre}",
        "eliminable": True, "activa": activa,
        "icono": "fa-whatsapp", "marca": True, "campos": [
            {"clave": numero, "etiqueta": "Número visible", "tipo": "text",
             "ayuda": "Con código de país, sin espacios. Puede quedar vacío mientras se configura."},
            {"clave": identificador, "etiqueta": "Phone Number ID de Meta", "tipo": "text",
             "ayuda": "Identificador numérico de este número en Meta."},
            {"clave": f"{codigo}_WSP_WABA_ID", "etiqueta": "WABA ID (obligatorio para enviar)", "tipo": "text",
             "ayuda": "Debe pertenecer al Phone Number ID de esta clínica. Las plantillas se aprueban por WABA."},
            {"clave": f"{codigo}_WSP_APP_ID", "etiqueta": "App ID de Meta para esta clínica", "tipo": "text",
             "ayuda": "Necesario para subir imágenes o GIF de plantillas. Debe corresponder a la app que emitió el access token de esta clínica."},
            {"clave": f"{codigo}_WSP_ACCESS_TOKEN", "etiqueta": "Access token de esta clínica", "tipo": "password",
             "ayuda": "Token con acceso a la WABA y al número de esta clínica. No se comparte con otras clínicas."},
            {"tipo": "derivado", "etiqueta": "URL del webhook de esta clínica",
             "formula": ["url_base"], "ruta_fija": f"/api/whatsapp/webhook/{codigo}",
             "ayuda": "Usa esta URL en la app de Meta de esta clínica o como callback alternativo de su WABA."},
            {"clave": f"{codigo}_WSP_VERIFY_TOKEN", "etiqueta": "Verify token de esta clínica", "tipo": "password",
             "ayuda": "Usa un valor distinto al de las otras clínicas al registrar su URL de webhook en Meta."},
            {"clave": f"{codigo}_WSP_APP_SECRET", "etiqueta": "App Secret propio (opcional)", "tipo": "password",
             "ayuda": "Si esta clínica usa otra app de Meta, pega su App Secret. Vacío: usa el global."},
            {"clave": f"{codigo}_CRM_PHONE_NUMBER", "etiqueta": "Número WhatsApp del CRM", "tipo": "text",
             "ayuda": "Destino del botón «Ir a call center» para pacientes de esta clínica. Opcional para campañas."},
            {"clave": f"{codigo}_WSP_RATE_LIMIT_MODE", "etiqueta": "Modalidad del número", "tipo": "select",
             "opciones": ["estandar", "coexistencia"],
             "ayuda": "Coexistencia comparte número con la aplicación de WhatsApp Business y tiene un techo menor."},
            {"clave": f"{codigo}_WSP_RATE_LIMIT_MPS", "etiqueta": "Ritmo máximo solicitado (mensajes/s)", "tipo": "number",
             "ayuda": "Empieza en 10; se aplica el menor entre este valor y el techo seguro del modo, con margen reservado."},
            {"clave": f"{codigo}_WSP_RATE_LIMIT_VERIFIED", "etiqueta": "Capacidad verificada en Meta", "tipo": "bool",
             "ayuda": "Actívalo solo tras comprobar el modo y capacidad de este número en Meta. Sin verificar, el techo es 10/s estándar o 3/s coexistencia."},
        ],
    }


for _codigo, _nombre in CENTROS.items():
    _CONFIG_SECCIONES.append(_seccion_centro(_codigo, _nombre))


def _seccion_respuestas_centro(codigo: str, nombre: str) -> dict:
    return {
        "id": f"respuesta_{codigo.lower()}", "titulo": nombre,
        "icono": "fa-comment-dots",
        "campos": [
            {"clave": _clave_respuesta_sistema(codigo, tipo), "etiqueta": etiqueta,
             "tipo": "textarea", "ayuda": ayuda}
            for tipo, (etiqueta, _predeterminado, ayuda) in _RESPUESTAS_SISTEMA.items()
        ],
    }


def _config_valores(cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else config_all()
    claves = set(CONFIG_DEFAULTS)
    for codigo in catalogo_centros(cfg, incluir_desactivadas=True):
        claves.update(c["clave"] for c in _seccion_centro(codigo, "")["campos"]
                      if "clave" in c)
    valores = {c: ("" if c in ("wa_token", "reagendar_api_token_hash") or cfg.get(c) is None
                   else str(cfg.get(c))) for c in claves}
    # Los tokens Reservo se consultan solo desde el backend: ni GET ni PUT los
    # devuelven al navegador. El campo password siempre se vuelve a vaciar.
    for clave in CLAVES_TOKEN_RESERVO:
        valores[clave] = ""
    for codigo in catalogo_centros(cfg, incluir_desactivadas=True):
        for tipo in _RESPUESTAS_SISTEMA:
            valores[_clave_respuesta_sistema(codigo, tipo)] = _respuesta_sistema(tipo, codigo, cfg)
    return valores


def _estado_tokens_reservo(cfg: dict | None = None) -> dict[str, bool]:
    valores = cfg if cfg is not None else config_all()
    return {codigo: bool(str(valores.get(clave_token_reservo(codigo)) or "").strip())
            for codigo in RESERVO_CLINICAS}


def descargar_corpus_csv(origen: str = Query("completo"),
                        sesion: dict = Depends(solo_dev)):
    from snw.whatsapp.corpus_respuestas import preparar_csv

    if origen not in ("completo", "desidentificado", "ambos"):
        raise HTTPException(422, detail="Selecciona un corpus válido.")
    contenido = preparar_csv(origen)
    auditoria_registrar(sesion.get("usuario") or "", "corpus_csv_exportado", origen)
    fecha = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return StreamingResponse(contenido, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="corpus-{origen}-{fecha}.csv"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


def obtener_configuracion_completa(sesion: dict = Depends(solo_dev)):
    """Configuración completa, disponible solo para desarrolladores."""
    cfg = config_all(refresh=True)
    catalogo = catalogo_centros(cfg, incluir_desactivadas=True)
    activos = catalogo_centros(cfg)
    secciones = [seccion for seccion in _CONFIG_SECCIONES
                 if not seccion["id"].startswith("centro_")]
    secciones.extend(_seccion_centro(codigo, nombre, activa=codigo in activos)
                     for codigo, nombre in catalogo.items())
    secciones.extend(_seccion_respuestas_centro(codigo, nombre)
                     for codigo, nombre in catalogo.items())
    return {"secciones": secciones, "valores": _config_valores(cfg),
            "centros": listar_canales(cfg),
            "reservo_tokens_configurados": _estado_tokens_reservo(cfg),
            "wa_token_configurado": bool(cfg.get("wa_token")),
            "groq_api_key_configurada": bool(config_get("groq_api_key")),
            "supresion": resumen_supresion()}


class ReservoSincronizarIn(BaseModel):
    clinica_codigo: str = Field(..., min_length=2, max_length=8)
    fecha_desde: str = Field(..., min_length=10, max_length=10)
    fecha_hasta: str = Field(..., min_length=10, max_length=10)
    tratamientos: list[dict]


class ReservoBuscarTratamientosIn(BaseModel):
    clinica_codigo: str = Field(..., min_length=2, max_length=8)
    fecha_desde: str = Field(..., min_length=10, max_length=10)
    fecha_hasta: str = Field(..., min_length=10, max_length=10)


class ReservoProbarIn(BaseModel):
    fecha: str | None = Field(None, min_length=10, max_length=10)


class ReservoBaseIn(BaseModel):
    nombre_personalizado: str = Field(..., min_length=1, max_length=100)


def _fecha_reservo(valor: str) -> datetime.date:
    try:
        fecha = datetime.date.fromisoformat(valor)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, detail="Usa fechas válidas con formato AAAA-MM-DD.") from exc
    if fecha.isoformat() != valor:
        raise HTTPException(422, detail="Usa fechas válidas con formato AAAA-MM-DD.")
    return fecha


def _config_reservo_publica(cfg: dict | None = None) -> dict:
    valores = cfg if cfg is not None else config_all()
    return {"clinicas": [{
        "codigo": codigo, "nombre": nombre,
        "estado_atendido_codigo": str(valores.get(clave_estado_atendido_reservo(codigo)) or ""),
        "estado_atendido_verificado": str(valores.get(clave_estado_verificado_reservo(codigo)) or "").lower()
            in ("true", "1", "si", "sí"),
        "token_disponible": bool(str(valores.get(clave_token_reservo(codigo)) or "").strip()),
    } for codigo, nombre in RESERVO_CLINICAS.items()]}


def clinicas_recuperacion(sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.listar_clinicas()


def registrar_solicitud_recuperacion(
    body: recuperacion_pacientes.SolicitudRecuperacionIn,
    response: Response,
    clave: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
    sesion: dict = Depends(solo_admin),
):
    usuario = sesion["usuario"]
    solicitud, nueva = recuperacion_pacientes.registrar(usuario, clave, body)
    response.status_code = 202 if nueva else 200
    response.headers["Location"] = f"{recuperacion_pacientes.RUTA}/solicitudes/{solicitud['solicitud_id']}"
    if nueva:
        auditoria_registrar(usuario, "recuperacion_registrada", solicitud["solicitud_id"],
                            solicitud["clinica_codigo"])
    return solicitud


def listar_solicitudes_recuperacion(
    clinica_codigo: str | None = Query(None),
    cursor: int | None = Query(None, ge=1, le=2**64 - 1),
    limite: int = Query(25, ge=1, le=100),
    sesion: dict = Depends(solo_admin),
):
    return recuperacion_pacientes.listar(sesion["usuario"], clinica_codigo, cursor, limite)


def obtener_solicitud_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.obtener(sesion["usuario"], solicitud_id)


def borrar_analisis_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    usuario = sesion["usuario"]
    recuperacion_pacientes.borrar_analisis(usuario, solicitud_id)
    auditoria_registrar(usuario, "recuperacion_borrada", solicitud_id)


def obtener_resultado_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.obtener_resultado(sesion["usuario"], solicitud_id)


def descargar_base_recuperacion_csv(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    usuario = sesion["usuario"]
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT b.id, b.area_id, a.nombre_tabla_base"
            " FROM recuperacion_solicitudes s"
            " JOIN recuperacion_publicaciones p ON p.solicitud=s.id"
            " JOIN reservo_bases_contacto b ON b.id=p.base_id AND b.origen='RECUPERACION'"
            " LEFT JOIN areas a ON a.id=b.area_id"
            " WHERE s.usuario=%s AND s.solicitud_id=%s",
            (usuario, solicitud_id),
        )
        base = cur.fetchone()
    if not base:
        raise HTTPException(404, detail="No hay una base de recuperación disponible para esta solicitud.")
    if base["area_id"] is None:
        raise HTTPException(409, detail="Publica la base antes de descargar el CSV.")
    base_id = int(base["id"])
    tabla = f"pacientes_reservo_{base_id}"
    if base["nombre_tabla_base"] != tabla or not servicio_areas.tabla_fisica_existe(tabla):
        raise HTTPException(404, detail="La base publicada ya no está disponible.")
    auditoria_registrar(usuario, "recuperacion_csv_descargado", str(base_id))
    return _csv_pacientes_reservo(
        f"SELECT nombre AS paciente_nombre, apellido AS paciente_apellido,"
        f" telefono AS paciente_telefono, tratamiento_ultima_atencion AS tratamiento,"
        f" fecha_ultima_atencion FROM {tabla} ORDER BY id",
        (), f"recuperacion-base-{base_id}.csv", incluir_sin_nombre=True,
    )


def revisar_contactos_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.estado_revision_contactos(sesion["usuario"], solicitud_id)


def solicitar_revision_contactos_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin),
                                              body: recuperacion_pacientes.ComparacionBasesIn | None = None):
    return recuperacion_pacientes.solicitar_revision_contactos(sesion["usuario"], solicitud_id, body)


def listar_bases_comparacion_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.listar_bases_comparacion(sesion["usuario"], solicitud_id)


def asignar_clinica_comparacion(solicitud_id: str, base_id: int, sesion: dict = Depends(solo_admin)):
    base = recuperacion_pacientes.asignar_clinica_base(sesion["usuario"], solicitud_id, base_id)
    auditoria_registrar(sesion["usuario"], "recuperacion_asignar_clinica", f"{base_id}: {base['clinica_codigo']}")
    return base


def consultar_tratamientos_recuperacion(body: recuperacion_pacientes.ConsultaTratamientosIn,
                                       sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.registrar_consulta_tratamientos(sesion["usuario"], body)


def estado_tratamientos_recuperacion(consulta_id: str, sesion: dict = Depends(solo_admin)):
    return recuperacion_pacientes.obtener_consulta_tratamientos(sesion["usuario"], consulta_id)


def publicar_base_recuperacion(solicitud_id: str, sesion: dict = Depends(solo_admin)):
    usuario = sesion["usuario"]
    base, nueva = recuperacion_pacientes.publicar_base(usuario, solicitud_id)
    try:
        reservo_bases.integrar_bases(base["lista_generada_id"])
    except reservo_bases.ErrorIntegridadBaseReservo as exc:
        log_error(str(exc), exc, solo_tipo=True)
        raise HTTPException(
            503, detail="La base quedó guardada, pero no se pudo habilitar. "
                        f"Revisa el error de base de datos {exc.codigo_sql} en Configuración → Logs."
        ) from exc
    except Exception as exc:
        log_error("integrar base de recuperación", exc, solo_tipo=True)
        raise HTTPException(503, detail="No se pudo habilitar la base. Vuelve a intentar publicar.") from exc
    if nueva:
        auditoria_registrar(usuario, "recuperacion_publicada", solicitud_id,
                            str(base["lista_generada_id"]))
    return base


def listar_configuracion_reservo(sesion: dict = Depends(solo_admin)):
    return _config_reservo_publica(config_all(refresh=True))


def exportar_citas_usuario(body: citas_usuario.Solicitud, sesion: dict = Depends(solo_admin)):
    return citas_usuario.crear(body, sesion["usuario"])


def buscar_usuarios_reservo(body: citas_usuario.Periodo, sesion: dict = Depends(solo_admin)):
    return citas_usuario.crear(body, sesion["usuario"])


def listar_usuarios_reservo(clinica: str, sesion: dict = Depends(solo_admin)):
    return citas_usuario.listar_usuarios(clinica)


def estado_citas_usuario(sesion: dict = Depends(solo_admin)):
    return citas_usuario.estado(sesion["usuario"])


def reanudar_citas_usuario(job_id: int, sesion: dict = Depends(solo_admin)):
    return citas_usuario.reanudar(job_id, sesion["usuario"])


def transformar_citas_usuario(job_id: int, sesion: dict = Depends(solo_admin)):
    return citas_usuario.transformar(job_id, sesion["usuario"])


def cancelar_citas_usuario(job_id: int, sesion: dict = Depends(solo_admin)):
    return citas_usuario.cancelar(job_id, sesion["usuario"])


def probar_conexion_reservo(codigo: str, body: ReservoProbarIn | None = None,
                            sesion: dict = Depends(solo_admin)):
    if codigo not in RESERVO_CLINICAS:
        raise HTTPException(404, detail="Clínica Reservo no reconocida.")
    config = config_all(refresh=True)
    token = str(config.get(clave_token_reservo(codigo)) or "").strip()
    if not token:
        raise HTTPException(409, detail="Configura el token API de esta clínica en Configuración → Integraciones.")
    from zoneinfo import ZoneInfo
    hoy = datetime.datetime.now(ZoneInfo("America/Santiago")).date()
    fecha_muestra = _fecha_reservo(body.fecha) if body and body.fecha else hoy
    cliente = None
    try:
        cliente = reservo_pacientes.ClienteReservo(token)
        resultado = cliente.probar_conexion(fecha_muestra)
        auditoria_registrar(sesion.get("usuario", ""), "reservo_conexion_probada", codigo,
                            f"HTTP accesible; fecha {fecha_muestra}; muestra de {resultado['citas_en_muestra']} citas; sin guardar pacientes")
        return resultado
    except reservo_pacientes.ReservoError as exc:
        log_error(f"probar conexión Reservo {codigo}: {exc.categoria}")
        auditoria_registrar(sesion.get("usuario", ""), "reservo_conexion_fallida", codigo, exc.categoria)
        raise HTTPException(502, detail=exc.categoria) from exc
    except Exception as exc:
        log_error(f"probar conexión Reservo {codigo}", exc, solo_tipo=True)
        raise HTTPException(502, detail="No se pudo completar la prueba de conexión con Reservo.") from exc
    finally:
        if cliente:
            cliente.close()


def iniciar_busqueda_reservo(body: ReservoBuscarTratamientosIn, background_tasks: BackgroundTasks,
                             actualizar: bool = False, sesion: dict = Depends(solo_admin)):
    if body.clinica_codigo not in RESERVO_CLINICAS:
        raise HTTPException(404, detail="Clínica Reservo no reconocida.")
    if _fecha_reservo(body.fecha_desde) > _fecha_reservo(body.fecha_hasta):
        raise HTTPException(422, detail="La fecha inicial no puede ser posterior a la fecha final.")
    usuario = sesion["usuario"]
    identificador = reservo_pacientes.crear_busqueda(usuario)
    background_tasks.add_task(_buscar_tratamientos_reservo, identificador, body, usuario, actualizar)
    return {"id": identificador}


def _buscar_tratamientos_reservo(identificador, body, usuario, actualizar):
    contexto = f"Reservo búsqueda #{identificador} ({body.clinica_codigo}, {body.fecha_desde} a {body.fecha_hasta})"
    try:
        # Serializar escritores para que un reinicio no mezcle páginas de caché.
        with conectar() as conn, conn.cursor() as cur:
            clave = f"snw-tratamientos-{body.clinica_codigo}"
            cur.execute("SELECT GET_LOCK(%s, 20) AS adquirido", (clave,))
            if not (cur.fetchone() or {}).get("adquirido"):
                raise HTTPException(409, detail="Hay otra búsqueda en curso. Vuelve a intentarlo en unos segundos.")
            try:
                if reservo_pacientes.estado_busqueda(identificador, usuario)["estado"] != "ejecutando":
                    return
                print(f"[INFO] {contexto} iniciada", flush=True)
                resultado = _listar_tratamientos_reservo(body, {"usuario": usuario}, identificador, actualizar)
                if reservo_pacientes.avanzar_busqueda(identificador, resultado=resultado["items"]):
                    print(f"[INFO] {contexto} completada", flush=True)
            finally:
                cur.execute("SELECT RELEASE_LOCK(%s)", (clave,))
    except reservo_pacientes.TrabajoDetenido:
        print(f"[INFO] {contexto} cancelada", flush=True)
    except Exception as exc:
        detalle = str(exc.detail) if isinstance(exc, HTTPException) else "Falló la búsqueda de tratamientos."
        log_error(f"{contexto}: {detalle}", exc, solo_tipo=True)
        reservo_pacientes.avanzar_busqueda(identificador, error=detalle)


def obtener_busqueda_reservo(busqueda_id: int, sesion: dict = Depends(solo_admin)):
    try:
        return reservo_pacientes.estado_busqueda(busqueda_id, sesion["usuario"])
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


def cancelar_busqueda_reservo(busqueda_id: int, sesion: dict = Depends(solo_admin)):
    try:
        return reservo_pacientes.estado_busqueda(busqueda_id, sesion["usuario"], cancelar=True)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc


def cancelar_sincronizacion_reservo(job_id: int, sesion: dict = Depends(solo_admin)):
    try:
        reservo_pacientes.cancelar_sincronizacion(job_id)
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion["usuario"], "reservo_cancelar", str(job_id), "Consulta cancelada")
    return {"estado": "cancelado"}


def listar_tratamientos_reservo(body: ReservoBuscarTratamientosIn,
                                sesion: dict = Depends(solo_admin)):
    return _listar_tratamientos_reservo(body, sesion)


def _listar_tratamientos_reservo(body, sesion, busqueda_id=None, actualizar=False):
    if body.clinica_codigo not in RESERVO_CLINICAS:
        raise HTTPException(404, detail="Clínica Reservo no reconocida.")
    desde, hasta = _fecha_reservo(body.fecha_desde), _fecha_reservo(body.fecha_hasta)
    if desde > hasta:
        raise HTTPException(422, detail="La fecha inicial no puede ser posterior a la fecha final.")
    config = config_all(refresh=True)
    token = str(config.get(clave_token_reservo(body.clinica_codigo)) or "").strip()
    if not token:
        raise HTTPException(409, detail="Configura el token API de esta clínica en Configuración → Integraciones.")
    cliente = None
    try:
        estado_atendido = (str(config.get(clave_estado_atendido_reservo(body.clinica_codigo)) or "").strip()
                            if str(config.get(clave_estado_verificado_reservo(body.clinica_codigo)) or "").lower()
                            in ("true", "1", "si", "sí") else "")
        try:
            tratamientos = None if actualizar else reservo_pacientes.obtener_tratamientos_cache(
                body.clinica_codigo, desde, hasta, token)
            if tratamientos is not None and not reservo_pacientes.paginas_citas_cache(
                    body.clinica_codigo, desde, hasta, token, estado_atendido):
                tratamientos = None
        except Exception as exc:
            log_error("leer caché de tratamientos Reservo", exc, solo_tipo=True)
            tratamientos = None
        origen = "caché"
        if tratamientos is None:
            origen = "Reservo"
            cliente = reservo_pacientes.ClienteReservo(token)
            cache_disponible = True
            try:
                cache_disponible = reservo_pacientes.preparar_cache_citas(
                    body.clinica_codigo, desde, hasta, token)
            except Exception as exc:
                log_error("preparar caché de citas Reservo", exc, solo_tipo=True)
                cache_disponible = False
            paginas = 0

            def conservar_pagina(tramo_desde, tramo_hasta, pagina, citas):
                nonlocal paginas, cache_disponible
                if busqueda_id and not reservo_pacientes.avanzar_busqueda(busqueda_id):
                    raise reservo_pacientes.TrabajoDetenido()
                paginas += 1
                if cache_disponible:
                    try:
                        reservo_pacientes.guardar_pagina_citas_cache(
                            body.clinica_codigo, desde, hasta, token, paginas,
                            tramo_desde, tramo_hasta, pagina, citas, estado_atendido)
                    except Exception as exc:
                        log_error("guardar página de citas Reservo", exc, solo_tipo=True)
                        cache_disponible = False

            tratamientos = cliente.listar_tratamientos(desde, hasta, al_recibir_pagina=conservar_pagina)
            if cache_disponible:
                try:
                    minutos = max(1, min(1440, int(config.get("reservo_tratamientos_cache_minutos") or 30)))
                    reservo_pacientes.guardar_tratamientos_cache(
                        body.clinica_codigo, desde, hasta, token, tratamientos, minutos,
                        paginas, estado_atendido)
                except Exception as exc:
                    log_error("guardar caché de tratamientos Reservo", exc, solo_tipo=True)
        auditoria_registrar(sesion.get("usuario", ""), "reservo_tratamientos_consultados",
                            body.clinica_codigo,
                            f"Rango {desde} a {hasta}; {len(tratamientos)} nombres de tratamiento;"
                            f" origen {origen}; sin guardar pacientes")
        return {"items": tratamientos}
    except reservo_pacientes.TrabajoDetenido:
        raise
    except reservo_pacientes.ReservoError as exc:
        log_error(f"listar tratamientos Reservo {body.clinica_codigo}: {exc.categoria}")
        raise HTTPException(502, detail=exc.categoria) from exc
    except Exception as exc:
        log_error("listar tratamientos Reservo", exc, solo_tipo=True)
        raise HTTPException(502, detail="No se pudieron consultar los tratamientos de Reservo.") from exc
    finally:
        if cliente:
            cliente.close()


def iniciar_sincronizacion_reservo(body: ReservoSincronizarIn,
                                    sesion: dict = Depends(solo_admin)):
    desde, hasta = _fecha_reservo(body.fecha_desde), _fecha_reservo(body.fecha_hasta)
    config = config_all(refresh=True)
    try:
        job = reservo_pacientes.crear_sincronizacion(
            body.clinica_codigo, desde, hasta, sesion.get("usuario", ""), config,
            [item for item in body.tratamientos])
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except Exception as exc:
        log_error("crear sincronización Reservo", exc, solo_tipo=True)
        raise HTTPException(503, detail="No se pudo iniciar la sincronización.") from exc
    auditoria_registrar(sesion.get("usuario", ""), "reservo_sincronizacion_iniciada",
                        str(job["id"]), f"Clínica {job['clinica_codigo']}; rango {desde} a {hasta}")
    return job


def listar_sincronizaciones_reservo(limite: int = Query(50, ge=1, le=100),
                                   pagina: int | None = Query(None, ge=1),
                                     sesion: dict = Depends(solo_admin)):
    if pagina is not None:
        return reservo_pacientes.paginar_sincronizaciones(pagina, limite)
    return {"items": reservo_pacientes.listar_sincronizaciones(limite)}


def obtener_sincronizacion_reservo(job_id: int, sesion: dict = Depends(solo_admin)):
    job = reservo_pacientes.obtener_sincronizacion(job_id)
    if not job:
        raise HTTPException(404, detail="No se encontró la sincronización.")
    return job


def reintentar_sincronizacion_reservo(job_id: int, sesion: dict = Depends(solo_admin)):
    try:
        job = reservo_pacientes.reintentar_sincronizacion(
            job_id, sesion.get("usuario", ""), config_all(refresh=True))
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion.get("usuario", ""), "reservo_sincronizacion_reintentada",
                        str(job_id), f"Nueva sincronización #{job['id']}")
    return job


def deshacer_sincronizacion_reservo(job_id: int, sesion: dict = Depends(solo_admin)):
    try:
        resultado = reservo_pacientes.deshacer_sincronizacion(job_id)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except Exception as exc:
        log_error("deshacer búsqueda Reservo", exc, solo_tipo=True)
        raise HTTPException(503, detail="No se pudo deshacer la búsqueda.") from exc
    auditoria_registrar(sesion.get("usuario", ""), "reservo_sincronizacion_deshecha",
                        str(job_id), f"{resultado['pacientes_eliminados']} pacientes exclusivos eliminados")
    return resultado


def listar_bases_reservo(sesion: dict = Depends(solo_admin)):
    return {"items": reservo_pacientes.listar_bases_contacto()}


def previsualizar_base_reservo(job_id: int, body: ReservoBaseIn,
                               sesion: dict = Depends(solo_admin)):
    try:
        return reservo_pacientes.previsualizar_base_contactos(job_id, body.nombre_personalizado)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except Exception as exc:
        log_error("previsualizar base de contactos Reservo", exc, solo_tipo=True)
        raise HTTPException(503, detail="No se pudo preparar la vista previa.") from exc


def guardar_base_reservo(job_id: int, body: ReservoBaseIn,
                         sesion: dict = Depends(solo_admin)):
    try:
        base = reservo_pacientes.guardar_base_contactos(
            job_id, body.nombre_personalizado, sesion.get("usuario", ""))
        omitidos = reservo_bases.integrar_bases(base["id"])
        if omitidos:
            base["total"] -= omitidos
            base["telefonos_validos"] -= omitidos
            base["bloqueados"] += omitidos
        datos = next(f for f in reservo_bases.datos_por_area().values() if f['id'] == base['id'])
        base.update(area_id=datos['area_id'], nombre_tabla_base=datos['nombre_tabla_base'])
    except reservo_bases.ErrorIntegridadBaseReservo as exc:
        log_error(str(exc), exc, solo_tipo=True)
        raise HTTPException(503, detail=f"No se pudo habilitar la base. Error de base de datos {exc.codigo_sql}.") from exc
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except Exception as exc:
        log_error("guardar base de contactos Reservo", exc, solo_tipo=True)
        raise HTTPException(503, detail="No se pudo guardar la base de contactos.") from exc
    auditoria_registrar(sesion.get("usuario", ""), "reservo_base_creada", str(base["id"]),
                        f"{base['nombre']}; clínica {base['clinica_codigo']}; "
                        f"{base['total']} pacientes; autorizados en el origen Reservo")
    return base


def listar_pacientes_base_reservo(base_id: int, pagina: int = Query(1, ge=1),
                                  por_pagina: int = Query(25, ge=1, le=100),
                                  q: str = Query("", max_length=100),
                                  estado: str = Query("todos"),
                                  respuesta: str = Query("todas"),
                                  interes: str = Query("todos"),
                                  sesion: dict = Depends(solo_admin)):
    try:
        return reservo_pacientes.listar_pacientes_base_contacto(
            base_id, pagina, por_pagina, q, estado, respuesta, interes)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


def descargar_sincronizacion_reservo_csv(job_id: int, sesion: dict = Depends(solo_admin)):
    """Exporta la cohorte de una consulta, con columnas importables en SNW."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            job = reservo_pacientes._obtener_job_base(cur, job_id)
            tratamientos, _ = reservo_pacientes._detalle_tratamientos(job)
            if not tratamientos:
                raise ValueError("La consulta no conserva los tratamientos seleccionados.")
            cur.execute("SELECT 1 FROM reservo_sincronizacion_pacientes WHERE job_id=%s LIMIT 1", (job_id,))
            if not cur.fetchone():
                raise ValueError("La consulta no tiene pacientes asociados disponibles para exportar.")
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc

    uids = [item["uuid"] for item in tratamientos]
    marcadores = ",".join("%s" for _ in uids)
    auditoria_registrar(sesion.get("usuario") or "", "reservo_consulta_csv_descargado", str(job_id))
    return _csv_pacientes_reservo(
        "SELECT p.paciente_nombre,p.paciente_apellido,p.paciente_telefono,p.fecha_ultima_atencion,"
        "GROUP_CONCAT(DISTINCT t.tratamiento_nombre ORDER BY t.tratamiento_nombre SEPARATOR ', ') AS tratamiento "
        "FROM reservo_sincronizacion_pacientes sp JOIN reservo_pacientes p ON p.id=sp.paciente_id "
        "LEFT JOIN reservo_paciente_tratamientos t ON t.paciente_id=p.id "
        f"AND t.tratamiento_uuid IN ({marcadores}) WHERE sp.job_id=%s "
        "GROUP BY p.id,p.paciente_nombre,p.paciente_apellido,p.paciente_telefono,p.fecha_ultima_atencion ORDER BY p.id",
        (*uids, job_id), f"reservo-consulta-{int(job_id)}.csv",
    )


def _csv_pacientes_reservo(sql, parametros, archivo, *, incluir_sin_nombre=False):
    def celda_segura(valor, longitud):
        texto = str(valor or "").strip()
        prefijo = "'" if texto.lstrip().startswith(("=", "+", "-", "@")) else ""
        return prefijo + texto[:longitud - len(prefijo)]

    def generar_csv():
        from zoneinfo import ZoneInfo

        yield "\ufeff"
        buffer = _io.StringIO(newline="")
        escritor = _csv.writer(buffer, lineterminator="\r\n")
        escritor.writerow(["nombre", "apellido", "telefono", "tratamiento_ultima_atencion", "fecha_ultima_atencion"])
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        with conectar() as conn, conn.cursor(pymysql.cursors.SSDictCursor) as cur:
            cur.execute(sql, parametros)
            while True:
                filas = cur.fetchmany(500)
                if not filas:
                    break
                for fila in filas:
                    telefono = normalizar_telefono(str(fila.get("paciente_telefono") or ""))
                    if not telefono or (not incluir_sin_nombre and not str(fila.get("paciente_nombre") or "").strip()):
                        continue
                    fecha = fila.get("fecha_ultima_atencion")
                    if isinstance(fecha, datetime.datetime):
                        fecha = fecha.replace(tzinfo=datetime.timezone.utc).astimezone(ZoneInfo("America/Santiago")).date()
                    fecha_local = fecha.isoformat() if fecha else ""
                    escritor.writerow([celda_segura(fila.get("paciente_nombre"), 150),
                        celda_segura(fila.get("paciente_apellido"), 150), telefono[1:],
                        celda_segura(fila.get("tratamiento"), 500), fecha_local])
                contenido = buffer.getvalue()
                if contenido:
                    yield contenido
                buffer.seek(0)
                buffer.truncate(0)

    return StreamingResponse(generar_csv(), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{archivo}"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


def listar_pacientes_reservo(
        clinica: str | None = Query(None, max_length=8),
        tratamiento: str | None = Query(None, max_length=200),
        sincronizacion_id: int | None = Query(None, ge=1),
        desde: str | None = Query(None, min_length=10, max_length=10),
        hasta: str | None = Query(None, min_length=10, max_length=10),
        q: str | None = Query(None, max_length=100),
        pagina: int = Query(1, ge=1), por_pagina: int = Query(25, ge=10, le=100),
        sesion: dict = Depends(solo_admin)):
    if clinica and clinica not in RESERVO_CLINICAS:
        raise HTTPException(422, detail="Selecciona una clínica Reservo válida.")
    if tratamiento:
        tratamiento = " ".join(tratamiento.split()).strip()
    if desde:
        desde = _fecha_reservo(desde).isoformat()
    if hasta:
        hasta = _fecha_reservo(hasta).isoformat()
    if desde and hasta and desde > hasta:
        raise HTTPException(422, detail="La fecha inicial no puede ser posterior a la fecha final.")
    condiciones, parametros = [], []
    if clinica:
        condiciones.append("p.clinica_codigo=%s")
        parametros.append(clinica)
    if tratamiento:
        condiciones.append("EXISTS (SELECT 1 FROM reservo_paciente_tratamientos t"
                           " WHERE t.paciente_id=p.id AND t.tratamiento_nombre LIKE %s)")
        parametros.append(f"%{tratamiento}%")
    if sincronizacion_id:
        condiciones.append("EXISTS (SELECT 1 FROM reservo_sincronizacion_pacientes s"
                           " WHERE s.paciente_id=p.id AND s.job_id=%s)")
        parametros.append(sincronizacion_id)
    if desde:
        condiciones.append("DATE(p.ultima_sincronizacion_en)>=%s")
        parametros.append(desde)
    if hasta:
        condiciones.append("DATE(p.ultima_sincronizacion_en)<=%s")
        parametros.append(hasta)
    if q:
        patron = f"%{q.strip()}%"
        condiciones.append("(p.paciente_nombre LIKE %s OR p.paciente_apellido LIKE %s"
                           " OR p.cliente_uuid LIKE %s OR p.paciente_telefono LIKE %s)")
        parametros.extend([patron] * 4)
    where = " WHERE " + " AND ".join(condiciones) if condiciones else ""
    offset = (pagina - 1) * por_pagina
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS total FROM reservo_pacientes p" + where, parametros)
        total = int((cur.fetchone() or {}).get("total") or 0)
        cur.execute(
            "SELECT p.id,p.clinica_codigo,p.paciente_nombre,p.paciente_apellido,"
            "p.paciente_telefono,CONCAT('…',RIGHT(p.cliente_uuid,8)) AS cliente_uuid_parcial,"
            "p.primera_sincronizacion_en,p.ultima_sincronizacion_en,p.fecha_ultima_atencion,"
            "(SELECT GROUP_CONCAT(DISTINCT t.tratamiento_nombre ORDER BY t.tratamiento_nombre SEPARATOR ', ')"
            " FROM reservo_paciente_tratamientos t WHERE t.paciente_id=p.id) AS tratamientos_nombre"
            " FROM reservo_pacientes p" + where +
            " ORDER BY p.ultima_sincronizacion_en DESC,p.id DESC LIMIT %s OFFSET %s",
            (*parametros, por_pagina, offset),
        )
        filas = list(cur.fetchall())
    for fila in filas:
        fila["clinica_nombre"] = RESERVO_CLINICAS.get(fila["clinica_codigo"], fila["clinica_codigo"])
        for campo in ("primera_sincronizacion_en", "ultima_sincronizacion_en",
                      "fecha_ultima_atencion"):
            if fila.get(campo):
                fila[campo] = fila[campo].isoformat(sep=" ")
    return {"items": filas, "pagina": pagina, "por_pagina": por_pagina,
            "total": total, "paginas": (total + por_pagina - 1) // por_pagina}


def listar_centros_whatsapp(incluir_inactivas: bool = Query(False),
                           solo_con_envios: bool = Query(False),
                           sesion: dict = Depends(sesion_actual)):
    """Canales visibles para elegir emisor; nunca incluye el token compartido."""
    canales = listar_canales(config_all(refresh=True), incluir_inactivas=incluir_inactivas)
    if solo_con_envios:
        # El selector de estadísticas solo ofrece emisores con campañas enviadas.
        # Las filas históricas sin clínica siguen formando parte de «Todas».
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT centro_codigo FROM log_envios"
                " WHERE envio_id IS NOT NULL AND estado_envio = 'enviado'"
                " AND centro_codigo IS NOT NULL AND centro_codigo <> ''"
            )
            con_envios = {fila["centro_codigo"] for fila in cur.fetchall()}
        canales = [canal for canal in canales if canal["codigo"] in con_envios]
    return canales


def verificar_meta_clinica_whatsapp(codigo: str, sesion: dict = Depends(solo_dev)):
    """Comprobación explícita de la asociación WABA/número y permisos del token."""
    cfg = config_all(refresh=True)
    try:
        canal = resolver_centro(codigo, cfg)
    except ValueError:
        raise HTTPException(404, detail="Clínica no disponible.")
    if not canal["configured"]:
        raise HTTPException(409, detail=f"{canal['nombre']}: {', '.join(canal['problemas'])}.")
    ok, mensaje = verificar_canal_meta(canal, cfg, mostrar_numeros=True)
    return {"ok": ok, "mensaje": mensaje}


class NuevaClinicaIn(BaseModel):
    nombre: str = Field(min_length=2, max_length=100)


def agregar_clinica_whatsapp(body: NuevaClinicaIn, sesion: dict = Depends(solo_dev)):
    """Añade un emisor sin modificar ni borrar los centros existentes."""
    nombre = body.nombre.strip()
    if len(nombre) < 2:
        raise HTTPException(422, detail="Escribe un nombre para la clínica.")
    config = config_all()
    catalogo = catalogo_centros(config)
    if any(n.casefold() == nombre.casefold() for n in catalogo.values()):
        raise HTTPException(409, detail="Ya existe una clínica con ese nombre.")
    try:
        adicionales = json.loads(config.get("wa_clinicas_adicionales") or "[]")
        if not isinstance(adicionales, list):
            raise ValueError()
    except ValueError:
        raise HTTPException(500, detail="No se pudo leer el catálogo de clínicas.")
    codigo = "C" + secrets.token_hex(4)[:7].upper()
    while codigo in catalogo:
        codigo = "C" + secrets.token_hex(4)[:7].upper()
    adicionales.append({"codigo": codigo, "nombre": nombre})
    config_set({"wa_clinicas_adicionales": json.dumps(adicionales, ensure_ascii=False)})
    auditoria_registrar(sesion.get("usuario", ""), "clinica_wa_creada", codigo, nombre)
    return {"codigo": codigo, "nombre": nombre}


class ClinicaEstadoIn(BaseModel):
    activa: bool


def _comprobar_clinica_sin_envios(codigo: str, accion: str) -> None:
    with JOBS_LOCK:
        ocupado = any((job.get("emisor") or {}).get("codigo") == codigo and
                      job.get("estado") in ESTADOS_ENVIO_EN_CURSO for job in (*JOBS.values(), *cola.consultar().values()))
        ocupado = ocupado or any(pend.get("estado") == "pendiente" and
                                 (pend.get("emisor") or {}).get("codigo") == codigo
                                 for pend in PENDIENTES.values())
    if ocupado:
        raise HTTPException(409, detail=f"Esta clínica tiene un envío activo o pendiente de confirmación. Termínalo o cancélalo antes de {accion}.")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM envios_programados"
            " WHERE centro_codigo = %s AND estado IN ('pendiente', 'aprobado', 'enviando')",
            (codigo,),
        )
        if int((cur.fetchone() or {}).get("n") or 0):
            raise HTTPException(409, detail=f"Esta clínica tiene envíos programados activos. Cancélalos antes de {accion}.")
        # ELIMINAR bloquea el número en todos los emisores; no retirar uno
        # mientras alguna solicitud aún debe confirmarse en Meta.
        cur.execute("SELECT COUNT(*) AS n FROM supresion_telefonos"
                    " WHERE estado IN ('pendiente', 'procesando')")
        if int((cur.fetchone() or {}).get("n") or 0):
            raise HTTPException(409, detail="Hay solicitudes de eliminación pendientes. Espera a que terminen antes de retirar un número emisor.")


def cambiar_estado_clinica_whatsapp(codigo: str, body: ClinicaEstadoIn,
                                   sesion: dict = Depends(solo_dev)):
    """Pausa o reactiva un emisor sin borrar sus credenciales ni su historial."""
    config = config_all(refresh=True)
    catalogo = catalogo_centros(config, incluir_desactivadas=True)
    if codigo not in catalogo:
        raise HTTPException(404, detail="La clínica no existe o fue eliminada.")
    activa = codigo in catalogo_centros(config)
    if activa == body.activa:
        return {"codigo": codigo, "activa": activa}
    if not body.activa:
        _comprobar_clinica_sin_envios(codigo, "desactivarla")
    adicionales = json.loads(config.get("wa_clinicas_adicionales") or "[]")
    for item in adicionales:
        if item.get("codigo") == codigo:
            item["activo"] = body.activa
            item["eliminada"] = False
            break
    else:
        adicionales.append({"codigo": codigo, "nombre": catalogo[codigo],
                            "activo": body.activa, "eliminada": False})
    config_set({"wa_clinicas_adicionales": json.dumps(adicionales, ensure_ascii=False)})
    auditoria_registrar(sesion.get("usuario", ""),
                       "clinica_wa_activada" if body.activa else "clinica_wa_desactivada",
                       codigo, catalogo[codigo])
    return {"codigo": codigo, "activa": body.activa}


def eliminar_clinica_whatsapp(codigo: str, sesion: dict = Depends(solo_dev)):
    """Retira cualquier emisor; conserva su nombre para el historial."""
    config = config_all(refresh=True)
    catalogo = catalogo_centros(config, incluir_desactivadas=True)
    if codigo not in catalogo:
        raise HTTPException(404, detail="La clínica no existe o ya fue eliminada.")
    _comprobar_clinica_sin_envios(codigo, "eliminarla")
    adicionales = json.loads(config.get("wa_clinicas_adicionales") or "[]")
    for item in adicionales:
        if item.get("codigo") == codigo:
            item["activo"] = False
            item["eliminada"] = True
            break
    else:
        # Los centros originales viven en CENTROS, no en el catálogo dinámico.
        adicionales.append({"codigo": codigo, "nombre": catalogo[codigo],
                            "activo": False, "eliminada": True})
    cambios = {"wa_clinicas_adicionales": json.dumps(adicionales, ensure_ascii=False)}
    cambios.update({campo["clave"]: "" for campo in _seccion_centro(codigo, catalogo[codigo])["campos"]
                    if "clave" in campo})
    # Una clínica eliminada no debe conservar una credencial heredada sin uso.
    cambios[f"{codigo}_WSP_ACCESS_TOKEN"] = ""
    config_set(cambios)
    auditoria_registrar(sesion.get("usuario", ""), "clinica_wa_eliminada", codigo, catalogo[codigo])
    return {"codigo": codigo, "eliminada": True}


def actualizar_configuracion_completa(body: ConfigTodoIn, sesion: dict = Depends(solo_dev)):
    cambios: dict[str, str] = {}
    catalogo = catalogo_centros(incluir_desactivadas=True)
    claves_estado_reservo = {clave_estado_atendido_reservo(c) for c in RESERVO_CLINICAS}
    claves_verificado_reservo = {clave_estado_verificado_reservo(c) for c in RESERVO_CLINICAS}
    claves_verificado_reservo.update(recuperacion_pacientes.clave_cobertura(c) for c in RESERVO_CLINICAS)
    claves_umbral = {recuperacion_pacientes.clave_umbral(c) for c in RESERVO_CLINICAS}
    claves_clinicas = {c["clave"] for codigo, nombre in catalogo.items()
                       for c in _seccion_centro(codigo, nombre)["campos"] if "clave" in c}
    claves_respuestas = {_clave_respuesta_sistema(codigo, tipo): tipo
                        for codigo in catalogo for tipo in _RESPUESTAS_SISTEMA}
    for clave, valor in (body.cambios or {}).items():
        if clave == "reagendar_api_token_hash":
            raise HTTPException(400, detail="La credencial se rota desde la API de integración.")
        if clave == "wa_clinicas_adicionales":
            raise HTTPException(400, detail="Usa «Añadir clínica» para modificar el catálogo.")
        if clave not in CONFIG_DEFAULTS and clave not in claves_clinicas \
                and clave not in claves_respuestas:
            raise HTTPException(400, detail=f"Clave de configuración desconocida: «{clave}»")
        v = "" if valor is None else str(valor).strip()
        if clave in limites.LIMITES:
            _, minimo, maximo, etiqueta = limites.LIMITES[clave]
            if not re.fullmatch(r"[0-9]{1,4}", v) or not minimo <= int(v) <= maximo:
                raise HTTPException(422, detail=f"{etiqueta}. Usa un entero entre {minimo} y {maximo}.")
        if clave == "procesos_separados" and v not in ("true", "false"):
            raise HTTPException(422, detail="Selecciona si se deben separar los procesos.")
        if clave in claves_umbral and v and not recuperacion_pacientes.umbral_valido(v):
            raise HTTPException(422, detail="El umbral de recuperación debe estar entre 1 y 120 meses.")
        if clave in CLAVES_TOKEN_RESERVO:
            # Un campo password vacío nunca reemplaza un token válido.
            if not v:
                continue
            if len(v) > 4096 or any(ord(c) < 33 or ord(c) == 127 for c in v):
                raise HTTPException(422, detail="El token API de Reservo tiene un formato no válido.")
        if clave in claves_estado_reservo and (len(v) > 80 or any(ord(c) < 32 for c in v)):
            raise HTTPException(422, detail="El código de estado de Reservo no es válido.")
        if clave in claves_verificado_reservo:
            v = "true" if v.lower() in ("true", "1", "on", "si", "sí") else "false"
        if clave in claves_respuestas:
            tipo = claves_respuestas[clave]
            if not v or len(v) > 1000 or any(ord(c) < 32 and c not in "\n\t" for c in v):
                raise HTTPException(
                    422, detail="La respuesta debe tener entre 1 y 1000 caracteres "
                                "y no contener caracteres de control.")
            normalizado = v.casefold()
            variables_permitidas = {
                "preparado_interes": set(),
                "preparado_consulta": {"consulta"},
                "preparado_reagendar": {"paciente_nombre", "doctor_nombre", "clinica_nombre"},
            }
            if tipo in variables_permitidas:
                esperadas = variables_permitidas[tipo]
                encontradas = set(re.findall(r"\{([^{}]+)\}", v))
                sin_variables = re.sub(r"\{[^{}]+\}", "", v)
                if encontradas != esperadas or "{" in sin_variables or "}" in sin_variables:
                    detalle = ", ".join("{" + var + "}" for var in sorted(esperadas)) or "ninguna variable"
                    raise HTTPException(422, detail=f"El mensaje preparado debe usar exactamente: {detalle}.")
            if tipo == "baja" and not all(fragmento in normalizado for fragmento in
                                            ("eliminar", "permanent", "reincorpor", "origen")):
                raise HTTPException(
                    422, detail="La baja debe explicar ELIMINAR, el borrado permanente, "
                                "la reincorporación y el sistema de origen.")
            if tipo == "baja_prueba" and not all(fragmento in normalizado for fragmento in
                                                   ("eliminar", "prueba", "simul")):
                raise HTTPException(
                    422, detail="La baja de prueba debe aclarar que ELIMINAR "
                                "solo simula el borrado.")
        if clave == "reagendar_cors_origen" and v:
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", v):
                raise HTTPException(400, detail="El origen CSV debe ser un dominio HTTPS sin ruta ni barra final.")
        if clave in _CONFIG_ENUM and v not in _CONFIG_ENUM[clave]:
            raise HTTPException(400, detail=f"«{clave}»: usa uno de {', '.join(_CONFIG_ENUM[clave])}")
        if clave in ("intervalo_ms", "smtp_port", "groq_limite_hora",
                     "wa_rate_limit_umbral_pct", "wa_rate_limit_pausa_max_s",
                     "wa_rate_limit_espera_defecto_s", "wa_rate_limit_reintentos",
                     "wa_throughput_mps", "wa_messaging_limit_24h", "sesion_expira_horas",
                     "wa_dispatch_pair_seconds", "wa_dispatch_reserved_percent",
                     "wa_dispatch_max_retries", "wa_dispatch_backoff_base_seconds",
                     "wa_dispatch_backoff_max_seconds",
                     "plantillas_revision_minutos", "plantillas_badge_aprobada_minutos"):
            try:
                n = int(v or "0")
            except ValueError:
                raise HTTPException(400, detail=f"«{clave}» debe ser un número entero")
            minimo = 1 if clave == "smtp_port" else 0
            if clave == "wa_rate_limit_umbral_pct":
                n = min(100, n)
            if clave == "groq_limite_hora":
                n = min(100, max(1, n))
            v = str(max(minimo, n))
        if clave.endswith("_WSP_RATE_LIMIT_MPS"):
            try:
                v = str(min(1000, max(1, int(v))))
            except ValueError:
                raise HTTPException(400, detail=f"«{clave}» debe ser un número entero")
        if clave.endswith("_WSP_RATE_LIMIT_MODE") and v not in ("estandar", "coexistencia"):
            raise HTTPException(400, detail=f"«{clave}»: modalidad no reconocida")
        if clave.endswith("_WSP_RATE_LIMIT_VERIFIED"):
            v = "true" if v.lower() in ("true", "1", "on", "si", "sí") else "false"
        if clave == "call_center_numeros":
            partes = [re.sub(r"\D", "", p) for p in v.split(",")]
            v = ", ".join(dict.fromkeys(p for p in partes if p))
        if clave == "call_center_aviso_consulta":
            if not v or "mensaje automático" not in v.casefold() or len(v) > 1000:
                raise HTTPException(422, detail="El aviso debe incluir «mensaje automático» y tener menos de 1000 caracteres.")
        if clave == "call_center_patrones_consulta":
            from snw.whatsapp.intenciones_call_center import MOTIVOS
            try:
                catalogo_patrones = json.loads(v or "{}")
            except ValueError:
                raise HTTPException(422, detail="Los patrones deben ser JSON válido.")
            if not isinstance(catalogo_patrones, dict) or any(k not in MOTIVOS or not isinstance(frases, list)
                                                    or any(not isinstance(f, str)
                                                    or not 4 <= len(f) <= 80 or re.search(r"\d|@", f)
                                                    for f in frases)
                                                    for k, frases in catalogo_patrones.items()):
                raise HTTPException(422, detail="Patrones inválidos: usa motivos conocidos y frases de 4 a 80 caracteres, sin datos personales.")
            # Conservar el texto original para editarlo; el clasificador
            # normaliza una copia al comparar las respuestas recibidas.
            v = json.dumps(catalogo_patrones, ensure_ascii=False)
        if clave == "call_center_patrones_bot":
            try:
                catalogo_bots = json.loads(v or "{}")
            except ValueError:
                raise HTTPException(422, detail="Los patrones de bots deben ser JSON válido.")
            if (not isinstance(catalogo_bots, dict) or any(
                    tipo != "BOT" or not isinstance(frases, list) or not all(map(frase_bot_valida, frases))
                    for tipo, frases in catalogo_bots.items())):
                raise HTTPException(422, detail="Usa la categoría BOT y mensajes de 4 a 500 caracteres sin teléfonos ni correos.")
            v = json.dumps(catalogo_bots, ensure_ascii=False)
        if clave in ("smtp_tls", "wa_rate_limit_activo", "anti_flip_flop_dev"):
            v = "true" if v.lower() in ("true", "1", "on", "si", "sí") else "false"
        if clave == "reagendar_envio_activo":
            v = "true" if v.lower() in ("true", "1", "on", "si", "sí") else "false"
        if clave in ("reagendar_plantillas_json", "reagendar_clinicas_ids"):
            try:
                mapa = json.loads(v or "{}")
            except ValueError:
                raise HTTPException(422, detail="La asignación de clínicas debe ser JSON válido.")
            if not isinstance(mapa, dict) or len(mapa) > 100 or any(
                not isinstance(k, str) or not isinstance(val, str) or len(k) > 30
                or len(val) > 80 or not val for k, val in mapa.items()
            ):
                raise HTTPException(422, detail="La asignación de clínicas no es válida.")
            if clave == "reagendar_clinicas_ids" and any(
                not k.isdigit() or val not in catalogo_centros(incluir_desactivadas=True)
                for k, val in mapa.items()
            ):
                raise HTTPException(422, detail="El mapa de IDs contiene una clínica desconocida.")
            if clave == "reagendar_plantillas_json" and any(
                k not in catalogo_centros(incluir_desactivadas=True) for k in mapa
            ):
                raise HTTPException(422, detail="El mapa de plantillas contiene una clínica desconocida.")
            v = json.dumps(mapa, ensure_ascii=False)
        if clave == "groq_api_key":
            if len(v) > 512:
                raise HTTPException(422, detail="La clave de Groq es demasiado extensa.")
        if clave.endswith("_WSP_ACCESS_TOKEN") and len(v) > 2048:
            raise HTTPException(422, detail="El access token es demasiado extenso.")
        if clave.endswith(("_WSP_VERIFY_TOKEN", "_WSP_APP_SECRET")) and len(v) > 512:
            raise HTTPException(422, detail="La credencial del webhook es demasiado extensa.")
        if clave.endswith("_WSP_WABA_ID") and v and not re.fullmatch(r"[1-9]\d{4,30}", v):
            raise HTTPException(422, detail="El WABA ID debe ser numérico.")
        if clave.endswith("_WSP_APP_ID") and v and not re.fullmatch(r"[1-9]\d{4,30}", v):
            raise HTTPException(422, detail="El App ID de Meta debe ser numérico.")
        if clave.endswith("_CRM_PHONE_NUMBER") and v and not re.fullmatch(r"\+?[1-9]\d{7,14}", v):
            raise HTTPException(422, detail="El número CRM debe tener código de país y entre 8 y 15 dígitos.")
        cambios[clave] = v

    configuracion_anterior = config_all(refresh=True)
    for codigo_reservo in RESERVO_CLINICAS:
        clave_token_clinica = clave_token_reservo(codigo_reservo)
        clave_estado = clave_estado_atendido_reservo(codigo_reservo)
        clave_verificado = clave_estado_verificado_reservo(codigo_reservo)
        if clave_token_clinica in cambios:
            # Un token nuevo puede apuntar a otra cuenta Reservo; exige validar
            # de nuevo el estado «Atendido» antes de extraer pacientes.
            cambios[clave_verificado] = "false"
        estado_nuevo = cambios.get(clave_estado, str(configuracion_anterior.get(clave_estado) or "")).strip()
        estado_anterior = str(configuracion_anterior.get(clave_estado) or "").strip()
        if clave_estado in cambios and estado_nuevo != estado_anterior and clave_verificado not in cambios:
            # Cambiar el código invalida la confirmación anterior.
            cambios[clave_verificado] = "false"
        verificado = cambios.get(clave_verificado,
                                 str(configuracion_anterior.get(clave_verificado) or "false"))
        if verificado == "true" and not estado_nuevo:
            raise HTTPException(422, detail="Guarda el código de estado antes de confirmarlo.")

    if any(clave.endswith(("_WSP_ACCESS_TOKEN", "_WSP_VERIFY_TOKEN")) for clave in cambios):
        estado = {**config_all(refresh=True), **cambios}
        for sufijo, etiqueta in (("_WSP_ACCESS_TOKEN", "access token"),
                                ("_WSP_VERIFY_TOKEN", "Verify token")):
            usados: set[str] = set()
            for codigo in catalogo:
                valor = str(estado.get(f"{codigo}{sufijo}") or "").strip()
                if valor and valor in usados:
                    raise HTTPException(422, detail=f"Cada clínica debe tener un {etiqueta} distinto.")
                if valor:
                    usados.add(valor)

    if any(clave in cambios for codigo in catalogo for clave in claves_centro(codigo)):
        estado = {**config_all(), **cambios}
        for canal in listar_canales(estado):
            invalidos = [p for p in canal["problemas"] if "inválido" in p or "duplicado" in p]
            if invalidos:
                raise HTTPException(422, detail=f"{canal['nombre']}: {', '.join(invalidos)}")

    if cambios:
        config_set(cambios)
    return {"valores": _config_valores(), "centros": listar_canales(),
            "reservo_tokens_configurados": _estado_tokens_reservo(),
            "wa_token_configurado": bool(config_get("wa_token")),
            "groq_api_key_configurada": bool(config_get("groq_api_key"))}


def probar_api_wa(body: PruebaWAIn, sesion: dict = Depends(solo_dev)):
    """Envía un mensaje real vía la API oficial para validar las credenciales de WhatsApp."""
    cfg = leer_config()
    if cfg["metodo_envio"] != "api_oficial":
        raise HTTPException(400, detail="El método de envío no está en 'api_oficial' (cámbialo en Configuración)")

    emisor = _exigir_centro_envio(body.centro)
    canal = obtener_canal(cfg, emisor["phoneNumberId"])
    if canal is None or not canal.disponible():
        raise HTTPException(
            400,
            detail="Faltan el token o el phone ID de WhatsApp (configúralos en Configuración)",
        )

    telefono = normalizar_telefono(body.telefono)
    if telefono is None:
        raise HTTPException(400, detail=f"Formato de teléfono inválido: '{body.telefono}'")

    resultado = canal.enviar(telefono, body.mensaje)
    if len(resultado) == 3:
        ok, message_id, error = resultado
    else:
        ok, error = resultado
        message_id = None
    return {"ok": ok, "telefono": telefono, "error": error, "message_id": message_id}


def estado_rate_limit(sesion: dict = Depends(solo_dev)):
    """Consumo de cuota de la Graph API visto en la última respuesta de Meta y
    la espera que el sistema está aplicando (si la hay)."""
    estados = {fila["phone_id"]: fila for fila in estados_despacho()}
    ahora = datetime.datetime.utcnow()
    canales = []
    for canal in listar_canales():
        phone_id = canal.get("phoneNumberId")
        fila = estados.get(phone_id) or {}
        reglas = politica_despacho(phone_id) if canal["configured"] else None
        hasta = fila.get("bloqueado_hasta")
        canales.append({
            "centro": canal["codigo"], "configurado": canal["configured"],
            "mps_configurado": reglas["mps"] if reglas else None,
            "mps_actual": fila.get("mps_actual") or (reglas["mps_inicial"] if reglas else None),
            "espera_segundos": max(0, int((hasta - ahora).total_seconds())) if hasta else 0,
            "aceptados_meta": fila.get("enviados") or 0,
            "errores_130429": fila.get("errores_130429") or 0,
            "errores_131057": fila.get("errores_131057") or 0,
        })
    return {**wa_gobernador.estado(), "canales": canales}


# Plantillas cuyos envíos NO cuentan para el messaging limit de Meta: respuestas
# dentro de la ventana de 24 h (no son "iniciados por el negocio").
_CLAVES_NO_CUENTAN_LIMITE = ("call_center", "respuesta", "ajuste_manual")


def _limite_mensajeria_tier() -> int:
    try:
        return max(0, int(config_get("wa_messaging_limit_24h", "0") or 0))
    except (TypeError, ValueError):
        return 0


def _uso_mensajeria_24h(phone_id: str | None = None) -> int:
    """Usuarios ÚNICOS a los que el negocio escribió (mensajes iniciados por el
    negocio) en las últimas 24 h. Es lo que Meta cuenta para el messaging limit.
    `log_envios` es una tabla compartida, así que el conteo no depende del entorno."""
    marcadores = ", ".join(["%s"] * len(_CLAVES_NO_CUENTAN_LIMITE))
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(DISTINCT REPLACE(REPLACE(numero_telefono, '+', ''), ' ', '')) AS n"
                "  FROM log_envios"
                " WHERE estado_envio = 'enviado'"
                "   AND fecha_hora >= (NOW() - INTERVAL 24 HOUR)"
                "   AND COALESCE(plantilla_clave, '') NOT IN (" + marcadores + ")"
                + (" AND wa_phone_id = %s" if phone_id else ""),
                (*_CLAVES_NO_CUENTAN_LIMITE, *((phone_id,) if phone_id else ())),
            )
            fila = cur.fetchone() or {}
            return int(fila.get("n") or 0)
    except Exception as e:
        log_error("_uso_mensajeria_24h", e)
        return 0


def _estado_limite_mensajeria() -> dict:
    tier = _limite_mensajeria_tier()
    usados = _uso_mensajeria_24h()
    return {
        "tier": tier,
        "usados_24h": usados,
        "disponibles": (max(0, tier - usados) if tier else None),
        "ventana_horas": 24,
    }


def _limite_mensajeria_actual(phone_id: str | None = None) -> dict | None:
    """Cupo de messaging limit de Meta (compartido por entorno). None si no hay
    límite configurado. `disponibles` = usuarios únicos que aún se pueden
    contactar dentro de la ventana de 24 h."""
    tier = _limite_mensajeria_tier()
    if not tier:
        return None
    usados = _uso_mensajeria_24h(phone_id)
    return {"tier": tier, "usados_24h": usados, "disponibles": max(0, tier - usados)}


def _limite_mensajeria_info(amb: str, phone_id: str | None = None) -> dict | None:
    """Info del cupo para APLICARLO (enforcement): solo producción con la API
    oficial. None en cualquier otro caso."""
    if amb != "produccion" or config_get("metodo_envio", "").strip() != "api_oficial":
        return None
    return _limite_mensajeria_actual(phone_id)


def _limite_mensajeria_fecha(fecha: datetime.date, phone_id: str | None = None) -> dict | None:
    """Cupo de Meta previsto para una fecha: envíos realizados ese día más
    destinatarios únicos reservados en otros programados activos."""
    tier = _limite_mensajeria_tier()
    if not tier:
        return None

    normalizar_sql = "REPLACE(REPLACE(REPLACE(REPLACE(COALESCE({campo}, ''), '+', ''), ' ', ''), '-', ''), '(', '')"
    sent_tel = normalizar_sql.format(campo="numero_telefono")
    reserved_tel = normalizar_sql.format(campo="pd.telefono")
    estados = ("pendiente", "aprobado", "enviando")
    marcadores = ", ".join(["%s"] * len(_CLAVES_NO_CUENTAN_LIMITE))
    try:
        with conectar() as conn, conn.cursor() as cur:
            # Agrupar una sola vez: si ya salió un mensaje, la reserva del
            # mismo teléfono no consume otro cupo. Los rangos admiten índices.
            fin = fecha + datetime.timedelta(days=1)
            filtro_emisor = (phone_id,) if phone_id else ()
            cur.execute(
                "SELECT COUNT(*) AS usados, COALESCE(SUM(enviado),0) AS enviados FROM ("
                " SELECT tel, MAX(salio) AS enviado FROM ("
                f" SELECT BINARY {sent_tel} AS tel, 1 AS salio FROM log_envios"
                " WHERE estado_envio='enviado' AND fecha_hora >= %s AND fecha_hora < %s"
                " AND COALESCE(plantilla_clave,'') NOT IN (" + marcadores + ")"
                + (" AND wa_phone_id=%s" if phone_id else "") +
                " UNION ALL"
                f" SELECT BINARY {reserved_tel} AS tel, 0 AS salio FROM programado_destinatarios pd"
                " JOIN envios_programados ep ON ep.id=pd.prog_id"
                " WHERE ep.programado_para >= %s AND ep.programado_para < %s"
                " AND ep.estado IN (%s,%s,%s)"
                + (" AND ep.wa_phone_id=%s" if phone_id else "") +
                " ) movimientos WHERE tel<>'' GROUP BY tel) unicos",
                (fecha, fin, *_CLAVES_NO_CUENTAN_LIMITE, *filtro_emisor,
                 fecha, fin, *estados, *filtro_emisor),
            )
            conteo = cur.fetchone()
            enviados = int(conteo["enviados"])
            reservados = int(conteo["usados"]) - enviados
    except Exception as e:
        log_error(f"_limite_mensajeria_fecha {fecha}", e)
        raise HTTPException(503, detail="No se pudo calcular el cupo de Meta para la fecha elegida.")

    usados = enviados + reservados
    return {
        "tier": tier,
        "usados_24h": usados,
        "usados_dia": usados,
        "enviados_dia": enviados,
        "reservados_dia": reservados,
        "disponibles": max(0, tier - usados),
        "fecha": fecha.isoformat(),
    }


def _limite_mensajeria_aviso(amb: str, phone_id: str | None = None) -> dict | None:
    """Info del cupo para MOSTRARLO. En producción se muestra siempre que aplique
    (API oficial); en desarrollo solo si el límite diario ya se alcanzó, para
    poder indicarlo sin bloquear el envío."""
    if config_get("metodo_envio", "").strip() != "api_oficial":
        return None
    info = _limite_mensajeria_actual(phone_id)
    if not info:
        return None
    if amb == "desarrollo":
        return info if info["disponibles"] <= 0 else None
    if amb == "produccion" and config_get("metodo_envio", "").strip() == "api_oficial":
        return info
    return None


def estado_messaging_limit(sesion: dict = Depends(solo_admin)):
    """Cuántos usuarios únicos se contactaron en las últimas 24 h frente al
    límite de mensajería configurado (Meta: 250 / 1K / 10K / 100K / ilimitado)."""
    return _estado_limite_mensajeria()


class MessagingLimitIn(BaseModel):
    limite: int


def actualizar_messaging_limit(body: MessagingLimitIn, sesion: dict = Depends(solo_admin)):
    """El admin ajusta el límite diario de Meta (`wa_messaging_limit_24h`) según
    lo que indique el dashboard de WhatsApp Business. 0 = ilimitado."""
    valor = max(0, int(body.limite))
    config_set({"wa_messaging_limit_24h": str(valor)})
    return _estado_limite_mensajeria()


JOBS: dict = {}
PENDIENTES: dict = {}

# Un solo envío a la vez en toda la aplicación: mientras un job está en curso
# (en proceso o pausado), ningún otro usuario puede iniciar/confirmar otro.
# La consulta bajo el lock garantiza que dos peticiones simultáneas no pasen
# el chequeo las dos a la vez.
JOBS_LOCK = threading.Lock()
MAX_SOLICITUDES_SIMULTANEAS_POR_NUMERO = 4
_SEMAFOROS_EMISOR: dict[str, threading.BoundedSemaphore] = {}
_SEMAFOROS_EMISOR_LOCK = threading.Lock()


def _semaforo_emisor(phone_id: str) -> threading.BoundedSemaphore:
    """Comparte el cupo de solicitudes en vuelo entre campañas del proceso."""
    with _SEMAFOROS_EMISOR_LOCK:
        return _SEMAFOROS_EMISOR.setdefault(
            phone_id, threading.BoundedSemaphore(MAX_SOLICITUDES_SIMULTANEAS_POR_NUMERO))


ESTADOS_ENVIO_EN_CURSO = ("en_proceso", "pausado")


def _envio_en_curso(ambiente: str) -> dict | None:
    """Primer envío activo (en proceso o pausado) sobre esa base de datos, o
    None si no hay ninguno. El bloqueo es POR BASE: un envío en producción no
    impide iniciar otro en desarrollo (y al revés), y cada area
    (`pacientes_<slug>`) es su propia base. Se llama SIEMPRE bajo JOBS_LOCK."""
    for job in (*JOBS.values(), *cola.consultar().values()):
        if job.get("estado") in ESTADOS_ENVIO_EN_CURSO and job.get("base", job.get("ambiente")) == ambiente:
            return job
    return None


def _error_envio_en_curso(job: dict | None) -> HTTPException:
    """Mensaje para el usuario que intenta iniciar/confirmar un envío mientras
    hay otro en curso. Indica quién lo inició y qué se está enviando."""
    if job is None:
        return HTTPException(409, detail="Ya hay un envío en curso. Espera a que termine antes de iniciar otro.")
    quien = (job.get("nombre_enviador") or "").strip() or "otro usuario"
    plantilla = (job.get("plantilla") or {}).get("nombre") or ""
    base = job.get("base") or job.get("ambiente")
    if base == "produccion":
        ambiente = "producción"
    elif base in ("desarrollo", "pacientes_dev"):
        ambiente = "desarrollo"
    else:
        ambiente = f"la tabla {base}"
    partes = ["Ya hay un envío en curso"]
    if quien:
        partes.append(f"iniciado por {quien}")
    if plantilla:
        partes.append(f"con la plantilla «{plantilla}»")
    partes.append(f"en la base de {ambiente}.")
    partes.append("Espera a que termine antes de iniciar otro.")
    return HTTPException(409, detail=" ".join(partes))


def _fmt_moneda(monto: float, moneda: str) -> str:
    entero = float(monto).is_integer()
    s = (f"{monto:,.0f}" if entero else f"{monto:,.2f}").replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {moneda}"


def _rate_servicio(tarifa: dict | None, periodo: str) -> float:
    """Tarifa aplicable a mensajes de servicio (no-plantilla, ventana 24 h).

    Regla de Meta: el servicio cuesta lo mismo que utility/auth del mercado,
    sin tramos por volumen. Se usa la `service` explícita del rate card si
    trae valor; si no, se usa la de utility (respaldo: authentication).
    Solo desde el 01-10-2026 (antes era gratuito); `periodo` es inicio del
    período en formato comparable ("2026-10-01", "2026-10" o "2026").
    """
    ini = periodo if len(periodo) >= 10 else (periodo + "-01" if len(periodo) == 7 else periodo + "-01-01")
    return float(costos_wa.unitario(tarifa, "service", ini) or 0)


def _costo_estimado_por_clave(clave: str, total: int, *, tarifas=None) -> dict | None:
    """Costo aproximado de enviar `total` mensajes de esta plantilla, en la
    moneda de facturación de la cuenta (rate card CLP vigente en su fecha).
    Los mensajes de servicio usan `_rate_servicio` (tarifa explícita o la de
    utility como respaldo, desde el 01-10-2026).
    None si no hay tarifas descargadas o la plantilla no mapea a categoría
    (texto libre sin clave conocida)."""
    categorias = _categorias_por_clave() if tarifas is None else tarifas[0]
    cat = categorias.get(clave)
    if not cat:
        return None
    moneda, vig = _tarifa_base_estimacion() if tarifas is None else tarifas[1:]
    if cat == "service":
        rate = _rate_servicio(vig, time.strftime("%Y-%m-%d"))
    else:
        rate = (vig or {}).get(cat)
    if rate is None:
        return None
    return {
        "moneda": (vig or {}).get("moneda") or moneda,
        "categoria": cat,
        "rate": float(rate),
        "total": total,
        "costo": math.ceil(float(rate) * total),
    }


def _tarifas_para_estimacion(plantillas=None):
    return (_categorias_por_clave(plantillas), *_tarifa_base_estimacion())


def _tarifa_base_estimacion():
    moneda = _moneda_cuenta()
    return moneda, _tarifa_vigente(_tarifas_guardadas(moneda) or _tarifas_guardadas("USD"))


def _precio_reagendamiento(plantilla: dict, fecha: datetime.date | None = None) -> dict:
    """Instantánea previa al POST; no convertir falta de tarifa en precio cero."""
    categoria = str(plantilla.get("whatsapp_template_categoria") or "").strip().lower()
    precio = {"categoria": categoria if categoria in _CATS_FACTURABLES else None,
              "moneda": None, "unitario": None, "tarifa_fecha": None}
    if not precio["categoria"]:
        return precio
    try:
        dia = (fecha or datetime.date.today()).isoformat()
        moneda = _moneda_cuenta()
        tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
        vigentes = [t for t in tarifas if not t.get("efectiva_desde") or t["efectiva_desde"] <= dia]
        tarifa = _tarifa_para_fecha(vigentes, dia)
        if tarifa and tarifa.get(categoria) is not None:
            precio.update(unitario=tarifa[categoria], moneda=tarifa.get("moneda") or moneda,
                          tarifa_fecha=tarifa.get("efectiva_desde"))
    except Exception as exc:
        # La falta de un cálculo informativo no vuelve incierto un POST que
        # todavía no se ha realizado ni impide el aviso al paciente.
        log_error("reagendar: no se pudo obtener el precio del mensaje", exc, solo_tipo=True)
    return precio


def _formatear_entero(valor: int) -> str:
    return f"{int(valor):,}".replace(",", ".")


def _resumen_cupo_meta_html(info: dict | None, total: int) -> tuple[str, str]:
    """Resumen del messaging limit que se muestra al supervisor."""
    if not info:
        return (
            """
      <div style="background:#fff8e6; border-left:4px solid #d99a00; padding:14px 16px; margin:18px 0; border-radius:6px;">
        <p style="margin:0 0 6px; font-weight:bold; color:#7a5700;">Cupo diario de Meta</p>
        <p style="margin:0;">No fue posible determinar el límite configurado para esta cuenta. Revisa la configuración antes de aprobar.</p>
      </div>""",
            "cupo no disponible",
        )

    tier = max(0, int(info.get("tier") or 0))
    usados = max(0, int(info.get("usados_24h") or 0))
    disponibles = max(0, int(info.get("disponibles") or 0))
    total = max(0, int(total or 0))
    restantes = max(0, disponibles - total)
    tier_txt = _formatear_entero(tier)
    usados_txt = _formatear_entero(usados)
    disponibles_txt = _formatear_entero(disponibles)
    total_txt = _formatear_entero(total)
    restantes_txt = _formatear_entero(restantes)
    alerta = (
        "<p style=\"margin:10px 0 0; color:#b23b37; font-weight:bold;\">"
        "El cupo puede agotarse antes de la aprobación o ejecución si se realizan otros envíos."
        "</p>"
        if total > disponibles else ""
    )
    return (
        f"""
      <div style="background:#eef8f5; border-left:4px solid #128c7e; padding:14px 16px; margin:18px 0; border-radius:6px;">
        <p style="margin:0 0 8px; font-weight:bold; color:#0b665c;">Cupo diario de Meta</p>
        <table style="width:100%; border-collapse:collapse; font-size:13px;">
          <tr><td style="padding:4px 0; color:#66757f;">Límite de la cuenta</td><td style="padding:4px 0; text-align:right; font-weight:bold;">{tier_txt} usuarios únicos / 24 h</td></tr>
          <tr><td style="padding:4px 0; color:#66757f;">Contactados en las últimas 24 h</td><td style="padding:4px 0; text-align:right; font-weight:bold;">{usados_txt}</td></tr>
          <tr><td style="padding:4px 0; color:#66757f;">Disponibles ahora</td><td style="padding:4px 0; text-align:right; font-weight:bold; color:#0b665c;">{disponibles_txt}</td></tr>
          <tr><td style="padding:4px 0; color:#66757f;">Este envío</td><td style="padding:4px 0; text-align:right; font-weight:bold;">{total_txt}</td></tr>
          <tr style="border-top:1px solid #c9e3dd;"><td style="padding:7px 0 0; color:#66757f;">Saldo estimado después</td><td style="padding:7px 0 0; text-align:right; font-weight:bold; color:#0b665c;">{restantes_txt}</td></tr>
        </table>
        <p style="margin:10px 0 0; font-size:12px; color:#66757f;">El cálculo usa una ventana móvil de 24 horas, no un reinicio a medianoche.</p>
        {alerta}
      </div>""",
        f"{disponibles_txt} disponibles de {tier_txt}",
    )


def _html_correo_envio(*, solicitante: str, tipo: str, tipo_detalle: str, base_nombre: str,
                       total: int, plantilla_nombre: str, plantilla_texto: str,
                       costo: dict | None, url_confirmar: str, url_rechazar: str,
                       token: str, cupo_meta: dict | None = None) -> str:
    """Cuerpo del correo de confirmación/autorización de un envío masivo. Es el
    mismo para el envío manual y el programado: lo único que cambia es la línea
    «Tipo de envío» (manual o programado, con su fecha)."""
    costo_txt = _fmt_moneda(costo["costo"], costo["moneda"]) if costo else "no disponible"
    bloque_cupo, _ = _resumen_cupo_meta_html(cupo_meta, total)
    bloque_costo = f"""
      <div style="text-align:center; margin:26px 0;">
        <p style="margin:0 0 4px; font-size:13px; color:#66757f;">Costo aproximado de este envío</p>
        <p style="margin:0; font-size:40px; line-height:1.1; font-weight:bold; color:#d11a1a;">{costo_txt}</p>
        <p style="margin:8px 0 0; font-size:12px; color:#66757f;">{total} mensajes &times; {_fmt_moneda(costo['rate'], costo['moneda'])} c/u &middot; categoría {costo['categoria'].capitalize()}</p>
      </div>""" if costo else """
      <p style="text-align:center; margin:24px 0; font-size:13px; color:#b23b37; font-weight:bold;">
        Costo aproximado no disponible (revisa las tarifas de Meta en Estadísticas).
      </p>"""
    return f"""
    <html><body style="font-family: Arial, sans-serif; color: #24303c;">
      <h2>Solicitud de envío masivo</h2>
      <p><strong>{_html.escape(solicitante)}</strong> solicitó enviar la plantilla
      <strong>{_html.escape(plantilla_nombre)}</strong> a
      <strong>{total} personas</strong> desde la base de datos
      <strong>{_html.escape(base_nombre)}</strong>.</p>
      <p>Tipo de envío: <strong>{_html.escape(tipo)}</strong>{tipo_detalle}</p>
      {bloque_cupo}
      {bloque_costo}
      <div style="background:#f5f7f8; border-left:4px solid #128c7e; padding:14px 16px; margin:18px 0; border-radius:6px;">
        <p style="margin:0 0 6px; font-size:12px; color:#66757f; font-weight:bold;">Mensaje a enviar:</p>
        <p style="margin:0; white-space:pre-wrap; font-family:Consolas,monospace; font-size:13px; color:#24303c;">{_html.escape(plantilla_texto or '')}</p>
      </div>
      <p style="margin:24px 0;">
        <a href="{url_confirmar}" style="display:inline-block; background:#128c7e; color:#fff; padding:12px 22px; border-radius:8px; text-decoration:none; font-weight:bold;">Confirmar envío</a>
        &nbsp;&nbsp;
        <a href="{url_rechazar}" style="display:inline-block; background:#b23b37; color:#fff; padding:12px 22px; border-radius:8px; text-decoration:none; font-weight:bold;">Rechazar envío</a>
      </p>
      <p>Si no reconoces esta solicitud, ignora este correo.</p>
      <p style="font-size:12px; color:#66757f;">Token: {token}</p>
    </body></html>
    """


def _enviar_correo_html(destinos: list, subject: str, html: str) -> bool:
    """SMTP común a los correos de confirmación (manual y programado)."""
    c = _config_correo()
    emisor = c["emisor"]
    host, port, user, pwd, tls = c["host"], c["port"], c["user"], c["pwd"], c["tls"]
    try:
        msg = _armar_mensaje(subject, emisor, ", ".join(destinos), html)
        context = ssl.create_default_context()
        with smtplib.SMTP(host, port) as server:
            if tls:
                server.starttls(context=context)
            if user and pwd:
                server.login(user, pwd)
            server.sendmail(emisor, destinos, msg.as_string())
        print(f"[CORREO] Enviado a {', '.join(destinos)}: {subject}")
        return True
    except Exception as e:
        log_error(f"correo a {', '.join(destinos)}", e)
        return False


def _enviar_correo_confirmacion(token: str, total: int, plantilla_nombre: str, plantilla_texto: str,
                                 ambiente: str, plantilla_clave: str = "", solicitante: str = "",
                                 destinos_extra: list | None = None,
                                 area_nombre: str = "", cupo_meta: dict | None = None) -> bool:
    c = _config_correo()
    emisor, destino_global = c["emisor"], c["destino"]
    base = url_base()
    # Envío de un área: los ÚNICOS destinatarios son sus supervisores, nadie más.
    # Envío legacy (sin área): se mantiene el destino global configurado.
    solo_supervisores = destinos_extra is not None
    if solo_supervisores:
        destinos = []
        for d in destinos_extra or []:
            d = (d or "").strip().lower()
            if d and d not in destinos:
                destinos.append(d)
        if not destinos:
            log_error("_enviar_correo_confirmacion sin supervisores")
            return False
        if not emisor:
            log_error("correo de confirmación: emisor no configurado")
            return False
    else:
        if not emisor or not destino_global:
            log_error("correo de confirmación: emisor o destino no configurado")
            return False
        # El destinatario debe iniciar sesión con permiso de decisión.
        destinos = [destino_global]
    host, pwd = c["host"], c["pwd"]

    costo = _costo_estimado_por_clave(plantilla_clave, total)
    costo_txt = _fmt_moneda(costo["costo"], costo["moneda"]) if costo else "no disponible"
    _, cupo_asunto = _resumen_cupo_meta_html(cupo_meta, total)
    quien = solicitante.strip() or "usuario desconocido"

    if not host or not pwd:
        # Modo simulado: logear URL para pruebas sin SMTP real
        print(f"[CORREO SIMULADO] Para {', '.join(destinos)} desde {emisor}: solicitado por {quien} - confirmar {base}/api/notificaciones/confirmar/{token} | rechazar {base}/api/notificaciones/rechazar/{token} - {total} personas, plantilla '{plantilla_nombre}', base {ambiente}, costo aprox. {costo_txt}, Meta: {cupo_asunto}")
        return True

    confirm_url = f"{base}/api/notificaciones/confirmar/{token}"
    reject_url = f"{base}/api/notificaciones/rechazar/{token}"
    subject = (f"[SNW] {quien} pide confirmar un envío masivo - {total} destinatarios "
               f"(~{costo_txt}) | Meta: {cupo_asunto}")
    detalle_base = f" ({area_nombre.strip()})" if (area_nombre or "").strip() else ""

    html = _html_correo_envio(
        solicitante=quien,
        tipo="Manual",
        tipo_detalle="",
        base_nombre=f"{ambiente}{detalle_base}",
        total=total,
        plantilla_nombre=plantilla_nombre,
        plantilla_texto=plantilla_texto,
        costo=costo,
        url_confirmar=confirm_url,
        url_rechazar=reject_url,
        token=token,
        cupo_meta=cupo_meta,
    )
    return _enviar_correo_html(destinos, subject, html)


def renderizar_mensaje(texto: str, paciente: dict) -> str:
    reemplazos = {
        "{nombre}": paciente.get("nombre") or "",
        "{apellido}": paciente.get("apellido") or "",
    }
    for clave, valor in reemplazos.items():
        texto = texto.replace(clave, valor)
    return texto


def actualizar_estado_paciente(paciente_id: int, estado: str, ambiente: str, tabla: str | None = None,
                               whatsapp_message_id: str | None = None) -> None:
    t = tabla or tabla_pacientes(ambiente)
    if not columna_existe(t, "estado", ambiente):
        return
    sql = f"UPDATE {t} SET estado = %s WHERE id = %s"
    args = (estado, paciente_id)
    if estado == "enviado" and whatsapp_message_id:
        sql += (" AND NOT EXISTS (SELECT 1 FROM log_envios"
                " WHERE whatsapp_message_id = %s AND estado_whatsapp = 'failed')")
        args += (whatsapp_message_id,)
    # El webhook y el despacho pueden escribir a la vez. Se repite solo
    # esta transacción local, con una conexión nueva y el mismo ID de Meta.
    for intento in range(3):
        try:
            with conectar(ambiente) as conn, conn.cursor() as cur:
                cur.execute(sql, args)
                conn.commit()
            return
        except pymysql.err.OperationalError as exc:
            if not exc.args or exc.args[0] != 1213 or intento == 2:
                raise
            time.sleep(0.05 * (intento + 1))


def limpiar_interes_paciente(paciente_id: int, ambiente: str, tabla: str | None = None) -> None:
    """Al mandarle una plantilla nueva a un paciente, su interés/desinterés
    por la oferta ANTERIOR ya no aplica: queda «sin respuesta» hasta que
    conteste esta nueva oferta."""
    t = tabla or tabla_pacientes(ambiente)
    cols = columnas_tabla(t, ambiente)
    campos = [c for c in ("interesado", "no_interesado", "interes_plantilla_clave", "interes_fecha") if c in cols]
    if not campos:
        return
    set_sql = ", ".join(f"{c} = NULL" if c in ("interes_plantilla_clave", "interes_fecha") else f"{c} = 0" for c in campos)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE {t} SET {set_sql} WHERE id = %s", (paciente_id,))
        conn.commit()


def actualizar_telefono(paciente_id: int, telefono: str, ambiente: str, tabla: str | None = None) -> None:
    t = tabla or tabla_pacientes(ambiente)
    if not columna_existe(t, "telefono", ambiente):
        return
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE {t} SET telefono = %s WHERE id = %s", (telefono, paciente_id))
        conn.commit()


def registrar_historial(paciente_id, nombre, telefono, clave_plantilla, mensaje, estado, error=None,
                        ambiente="produccion", envio_id=None, whatsapp_message_id=None,
                        area_id=None, tabla_pacientes=None, emisor: dict | None = None, *,
                        guardar_emisor_sin_id=False) -> None:
    try:
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cols = columnas_tabla("log_envios", ambiente)
            extra_col, extra_val = "", ()
            if "area_id" in cols and "tabla_pacientes" in cols:
                extra_col = ", area_id, tabla_pacientes"
                extra_val = (area_id, tabla_pacientes)
            if "wa_phone_id" in cols:
                extra_col += ", wa_phone_id"
                extra_val += (emisor.get("phoneNumberId") if emisor and (whatsapp_message_id or guardar_emisor_sin_id)
                              else None,)
            if "centro_codigo" in cols:
                extra_col += ", centro_codigo"
                extra_val += ((emisor or {}).get("codigo"),)
            if "numero_emisor" in cols:
                extra_col += ", numero_emisor"
                extra_val += ((emisor or {}).get("phoneNumber"),)
            if "cm_prueba" in cols:
                extra_col += ", cm_prueba"
                extra_val += (int(ambiente == "desarrollo" or normalizar_telefono(telefono or "") in
                                  _numeros_prueba_editables("produccion")),)
            extra_placeholders = ", ".join("%s" for _ in extra_val)
            cur.execute(
                "INSERT INTO log_envios (envio_id, paciente_id, nombre_paciente, numero_telefono, mensaje,"
                f" plantilla_clave, estado_envio, descripcion_error, whatsapp_message_id, estado_whatsapp{extra_col})"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s"
                + (f", {extra_placeholders})" if extra_val else ")"),
                (envio_id, paciente_id, nombre, telefono, mensaje, clave_plantilla, estado, error,
                 whatsapp_message_id, "sent" if estado == "enviado" and whatsapp_message_id else None,
                 *extra_val),
            )
            conn.commit()
    except Exception as e:
        log_error("historial: no se pudo registrar", e)


def crear_envio_batch(base_datos, plantilla_clave, plantilla_nombre, total, ambiente, usuario: str = "",
                      area_id=None, tabla_pacientes=None, programado_id=None,
                      emisor: dict | None = None, estado: str = "en_proceso",
                      reservo_lista_id: int | None = None) -> int | None:
    try:
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cols = columnas_tabla("envios", ambiente)
            extra_col, extra_val = "", ()
            if "area_id" in cols and "tabla_pacientes" in cols:
                extra_col = ", area_id, tabla_pacientes"
                extra_val = (area_id, tabla_pacientes)
            if "programado_id" in cols:
                extra_col += ", programado_id"
                extra_val += (programado_id,)
            if "reservo_lista_id" in cols:
                extra_col += ", reservo_lista_id"
                extra_val += (reservo_lista_id,)
            for columna, valor in (("centro_codigo", (emisor or {}).get("codigo")),
                                   ("wa_phone_id", (emisor or {}).get("phoneNumberId")),
                                   ("numero_emisor", (emisor or {}).get("phoneNumber"))):
                if columna in cols:
                    extra_col += f", {columna}"
                    extra_val += (valor,)
            placeholders = ", ".join("%s" for _ in extra_val)
            cur.execute(
                "INSERT INTO envios (base_datos, plantilla_clave, plantilla_nombre, total_pacientes, estado, usuario"
                f"{extra_col})"
                " VALUES (%s, %s, %s, %s, %s, %s" + (f", {placeholders})" if extra_val else ")"),
                (base_datos, plantilla_clave, plantilla_nombre, total, estado,
                 (usuario or "").strip().lower() or None,
                 *extra_val),
            )
            conn.commit()
            return cur.lastrowid
    except Exception as e:
        log_error("envío: no se pudo crear batch", e)
        return None


def actualizar_envio_batch(envio_id, ambiente, enviados=None, fallidos=None,
                          invalidos=None, estado=None) -> None:
    if envio_id is None:
        return
    cambios = [(clave, valor) for clave, valor in (
        ("enviados", enviados), ("fallidos", fallidos),
        ("invalidos", invalidos), ("estado", estado)) if valor is not None]
    if not cambios:
        return
    sql = "UPDATE envios SET " + ", ".join(f"{clave} = %s" for clave, _ in cambios) + " WHERE id = %s"
    args = (*(valor for _, valor in cambios), envio_id)
    for intento in range(3):
        try:
            with conectar(ambiente) as conn, conn.cursor() as cur:
                cur.execute(sql, args)
                conn.commit()
            return
        except pymysql.err.OperationalError as e:
            if e.args[0] == 1213 and intento < 2:
                time.sleep(0.05 * (intento + 1))
                continue
            log_error("envío: no se pudo actualizar batch", e)
            return
        except Exception as e:
            log_error("envío: no se pudo actualizar batch", e)
            return


def _encolar_o_iniciar(job_id, background_tasks):
    if not cola.habilitada or JOBS[job_id].get("metodo") != "api_oficial":
        background_tasks.add_task(procesar_job, job_id)
        return
    job = JOBS[job_id]
    try:
        cola.encolar(job_id, job)
    except Exception:
        actualizar_envio_batch(job["envio_id"], job["ambiente"], estado="error")
        raise
    finally:
        with JOBS_LOCK:
            JOBS.pop(job_id, None)


def procesar_job(job_id: str) -> None:
    """Wrapper: garantiza que cualquier error del envío quede en consola y
    marque el job como fallido en vez de morir en silencio."""
    # El middleware HTTP puede cerrar su captura antes de que termine el envío.
    with accion_de_error("procesar envío manual", captura_independiente=True):
        try:
            with procesamiento("envio"):
                _procesar_job(job_id)
        except Exception as e:
            log_error(f"procesar_job({job_id})", e)
            job = JOBS.get(job_id)
            if job is not None:
                job["estado"] = "error"
                job["detalle"] = f"Error interno del envío: {e}"
                actualizar_envio_batch(job.get("envio_id"), job.get("ambiente"),
                                      enviados=job.get("enviados", 0),
                                      fallidos=job.get("fallidos", 0),
                                      invalidos=job.get("invalidos"), estado="error")
        finally:
            job = JOBS.get(job_id)
            if job and job.get("programado_id"):
                estado = {"completado": "enviado", "cancelado": "cancelado"}.get(job.get("estado"), "error")
                motivo = job.get("detalle") or job.get("nota_programado") or ""
                _marcar_prog(job["programado_id"], estado, motivo, job_id)


def _exigir_centro_envio(codigo: str | None) -> dict:
    if not codigo:
        raise HTTPException(422, detail="Selecciona el centro y número de WhatsApp emisor.")
    try:
        canal = resolver_centro(codigo, config_all(refresh=True))
    except ValueError:
        raise HTTPException(422, detail="Centro emisor desconocido.")
    if not canal["configured"]:
        raise HTTPException(409, detail=f"{canal['nombre']}: {', '.join(canal['problemas'])}.")
    if (config_get("metodo_envio") or "").strip() == "api_oficial":
        ok, mensaje = verificar_canal_meta(canal, config_all(refresh=True))
        if not ok:
            raise HTTPException(409, detail=f"{canal['nombre']}: {mensaje}")
    return canal


def _exigir_emisor_de_plantilla(plantilla: dict, centro_codigo: str | None,
                               area_id: int | None = None) -> None:
    """Una plantilla aprobada en una clínica solo sale desde su emisor."""
    asignado = plantilla.get("centro_codigo")
    if not asignado:
        raise HTTPException(409, detail=(
            "La plantilla no tiene una clínica asociada. Sincronízala desde su clínica "
            "antes de enviar mensajes."))
    if centro_codigo != asignado:
        raise HTTPException(422, detail=(
            "El centro emisor debe ser el de la plantilla. Selecciona una plantilla "
            "de este centro o usa su número asociado."))
    if area_id is not None:
        base = reservo_bases.datos_por_area().get(int(area_id))
        if base and not mismo_centro(base['clinica_codigo'], centro_codigo):
            raise HTTPException(422, detail="La base solo puede enviarse desde su clínica.")


def _emisor_vigente(emisor: dict | None) -> bool:
    if not emisor:
        return False
    try:
        actual = resolver_centro(emisor.get("codigo"), config_all(refresh=True))
    except (ValueError, RuntimeError):
        return False
    return bool(actual["configured"] and actual["phoneNumberId"] == emisor.get("phoneNumberId")
                and actual["phoneNumber"] == emisor.get("phoneNumber"))


def _paciente_habilitado_antes_de_enviar(paciente_id: int, telefono: str,
                                          ambiente: str, tabla: str, emisor: dict | None = None,
                                          *, programado_id: int | None = None, clave_unica: str | None = None) -> bool:
    """Revalida bajas, borrados y envíos previos antes del despacho."""
    try:
        with almacenamiento.conectar_rapido(ambiente) as conn, conn.cursor() as cur:
            cond = "id = %(paciente_id)s AND NOT " + reservas_programadas.existe_reserva_sql(
                "%(telefono_destino)s", "%(programado_id)s", parametro=True)
            params = {"paciente_id": paciente_id, "telefono_destino": normalizar_telefono(telefono),
                      "programado_id": programado_id or 0}
            if ambiente != "desarrollo" and emisor:
                params.update(_parametros_envio_anterior(emisor, clave_unica))
                cond += " AND " + _condicion_sin_envio_anterior("%(telefono_destino)s", clave_unica=clave_unica)
            cur.execute(f"SELECT p.telefono, p.whatsapp_opt_out FROM {tabla} p WHERE " + cond, params)
            fila = cur.fetchone()
        return bool(fila and not fila.get("whatsapp_opt_out")
                    and normalizar_telefono(fila.get("telefono") or "") == normalizar_telefono(telefono))
    except Exception as e:
        log_error("_paciente_habilitado_antes_de_enviar", e)
        return False


def _trabajadores_envio(mps: int) -> int:
    # Solapar hasta dos segundos de latencia sin superar la concurrencia
    # configurada. Conservar el modo secuencial de un mensaje por segundo.
    return 1 if mps <= 1 else min(MAX_SOLICITUDES_SIMULTANEAS_POR_NUMERO, 2 * mps)


def _procesar_job_api_concurrente(job_id: str, canal: MotorApiOficial, job=None) -> None:
    """Despacha una campaña por lotes acotados, sin perder resultados en vuelo.

    Pausa/cancelación detienen nuevas solicitudes. Ante una respuesta incierta
    se detiene el despacho y se registran las respuestas ya iniciadas; jamás
    se reintenta automáticamente el destinatario incierto.
    """
    job = job if job is not None else JOBS[job_id]
    durable = job.get("durable", False)
    amb = job["ambiente"]
    tabla_area = job.get("tabla_area")
    tabla = tabla_area or tabla_pacientes(amb)
    emisor = job.get("emisor") or {}
    plantilla = job.get("plantilla")
    clave = (plantilla or {}).get("clave")
    envio_id = job.get("envio_id")
    area_id = job.get("area_id")
    destinatarios = iter(job["destinatarios"])
    try:
        reglas = politica_despacho(emisor["phoneNumberId"])
        trabajadores = _trabajadores_envio(int(reglas["mps"]))
    except Exception as exc:
        log_error(f"procesar_job {job_id}: política de despacho", exc)
        job["estado"] = "error"
        job["detalle"] = "No se pudo verificar el ritmo del número emisor. No se inició el envío."
        actualizar_envio_batch(envio_id, amb, estado="error")
        return
    detener = threading.Event()
    cupo_emisor = _semaforo_emisor(emisor["phoneNumberId"])

    def activo() -> bool:
        while job.get("pausado") and not job.get("cancelado") and not detener.is_set():
            if durable and cola.deteniendo.is_set():
                return False
            job["estado"] = "pausado"
            time.sleep(0.2)
        if job.get("cancelado") or detener.is_set():
            return False
        job["estado"] = "en_proceso"
        return True

    def fallido(d: dict, motivo: str, *, registrar: bool = False) -> None:
        with JOBS_LOCK:
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "detalle": motivo})
        if durable and not d.get("confirmado"):
            cola.terminar_turno(job_id, d["id"], "error")
        if registrar:
            registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                                d["mensaje"], "error", motivo, ambiente=amb,
                                envio_id=envio_id, area_id=area_id,
                                tabla_pacientes=tabla_area, emisor=emisor)

    def trabajador(d: dict) -> None:
        if durable and job.get("pausado"):
            job["cedido"] = True
            return
        if not activo():
            return
        while not cupo_emisor.acquire(timeout=0.2):
            if not activo():
                return
        try:
            # Frenar antes de consultar MySQL, incluso si el destinatario se descarta.
            while espera := freno_masivo.espera():
                if durable and (cola.deteniendo.is_set() or job.get("pausado")):
                    job["cedido"] = True
                    return
                if detener.wait(min(espera, 0.2)) or not activo():
                    return
            # La cohorte se vuelve a comprobar después de obtener el cupo:
            # una baja recibida mientras esperaba no debe salir a Meta.
            if not activo():
                return
            if not _paciente_habilitado_antes_de_enviar(
                    d["id"], d["telefono"], amb, tabla, emisor,
                    programado_id=job.get("programado_id"), clave_unica=job.get("clave_unica")):
                fallido(d, "Paciente no disponible: reserva, baja, envío anterior o registro modificado")
                return
            bloqueo = _restriccion_envio_desarrollo(amb, tabla_area, d["telefono"])
            if bloqueo:
                fallido(d, bloqueo, registrar=True)
                return
            if not _emisor_vigente(emisor):
                detener.set()
                job["detalle"] = "El número emisor cambió durante el envío. Se detuvo el lote."
                return
            if not activo():
                return
            if durable:
                while not cola.iniciar(job_id, d["id"]):
                    if cola.deteniendo.is_set():
                        return
                    control = cola.consultar(job_id).get(job_id)
                    if not control or control["cancelado"]:
                        job["cancelado"] = True
                        return
                    if not control["pausado"]:
                        raise RuntimeError("No se pudo confirmar la reserva del destinatario")
                    if not activo():
                        return
                    time.sleep(.2)
            try:
                ok, message_id, error = canal.enviar(
                    d["telefono"], d["mensaje"], plantilla=plantilla,
                    variables=d.get("variables"))
            except EnvioInterrumpido:
                return
            except ResultadoEnvioIncierto as exc:
                log_error(f"procesar_job {job_id}: resultado incierto", exc)
                job["detalle"] = ("Envío detenido: Meta pudo aceptar un mensaje cuya respuesta "
                                  "no se recibió. Revisa el historial de Meta antes de reintentar.")
                detener.set()
                return
            except FalloInfraestructuraDespacho as exc:
                log_error(f"procesar_job {job_id}: infraestructura de despacho", exc)
                job["detalle"] = ("Envío detenido: no se pudo verificar el canal o su capacidad. "
                                  "Revisa el servidor antes de volver a iniciar el lote.")
                detener.set()
                return
        finally:
            cupo_emisor.release()

        # La petición pudo terminar después de una pausa o cancelación: el
        # resultado conocido se conserva para evitar un reenvío accidental.
        if esta_suprimido(d["telefono"]):
            fallido(d, "Número suprimido")
            return
        if durable:
            escritor.confirmar(d, ok, message_id, error)
            d["confirmado"] = True
        else:
            registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                                d["mensaje"], "enviado" if ok else "error", error,
                                ambiente=amb, envio_id=envio_id,
                                whatsapp_message_id=message_id if ok else None,
                                area_id=area_id, tabla_pacientes=tabla_area, emisor=emisor)
        if ok:
            with JOBS_LOCK:
                job["enviados"] += 1
                marcas = job.setdefault("aceptados_ultimos", [])
                marcas.append(time.monotonic())
                while marcas and marcas[0] < marcas[-1] - 60:
                    marcas.pop(0)
        else:
            fallido(d, error or "Meta rechazó el mensaje")
        if durable:
            return
        actualizar_estado_paciente(d["id"], "enviado" if ok else "error", amb,
                                  tabla=tabla_area, whatsapp_message_id=message_id if ok else None)
        if ok:
            limpiar_interes_paciente(d["id"], amb, tabla=tabla_area)
    asignacion = threading.Lock()

    def consumir_destinatarios() -> None:
        with canal.reutilizar_ciclo():
            while not detener.is_set() and not job.get("cancelado"):
                if durable and (cola.deteniendo.is_set() or job.get("pausado")):
                    job["cedido"] = True
                    return
                try:
                    with asignacion:
                        destinatario = next(destinatarios, None)
                        if destinatario is None:
                            return
                    trabajador(destinatario)
                except Exception as exc:
                    log_error(f"procesar_job {job_id}: trabajador", exc)
                    job["detalle"] = ("Envío detenido por un error interno. Revisa el historial del lote "
                                      "y verifica los mensajes ya aceptados antes de reintentar.")
                    detener.set()
                    return

    resultados = Resultados(job_id, job, tabla) if durable else nullcontext()
    with resultados as escritor, canal.servicio.cliente_compartido_envio(continuar=activo):
        with ThreadPoolExecutor(max_workers=trabajadores) as pool:
            # El contexto enlaza los errores del trabajador con el log del lote.
            futuros = [pool.submit(contextvars.copy_context().run, consumir_destinatarios)
                       for _ in range(trabajadores)]
            for futuro in futuros:
                futuro.result()
    job["actual"] = ""
    if detener.is_set():
        job["estado"] = "error"
    elif job.get("cancelado"):
        job["estado"] = "cancelado"
        job["detalle"] = job.get("cancelado_motivo") or "Cancelado por el usuario"
    else:
        job["estado"] = "error" if job["fallidos"] and not job["enviados"] else "completado"
    if not durable:
        actualizar_envio_batch(envio_id, amb, enviados=job["enviados"],
                              fallidos=job["fallidos"], invalidos=job.get("invalidos"),
                              estado=job["estado"])


def _procesar_job(job_id: str) -> None:
    job = JOBS[job_id]
    amb = job["ambiente"]
    t_esp = job.get("tabla_area")
    esp_id = job.get("area_id")
    cfg = leer_config()
    if job.get("metodo") and cfg.get("metodo_envio") != job["metodo"]:
        raise RuntimeError("El método de envío cambió después de iniciar la campaña")
    emisor = job.get("emisor") or {}
    if not _emisor_vigente(emisor):
        job["estado"] = "error"
        job["detalle"] = "El número emisor cambió o dejó de estar disponible. Revisa el centro antes de reintentar."
        actualizar_envio_batch(job.get("envio_id"), amb, estado="error")
        return
    canal = obtener_canal(cfg, emisor.get("phoneNumberId"))
    clave = job.get("plantilla", {}).get("clave")
    plantilla_datos = job.get("plantilla")
    envio_id = job.get("envio_id")

    if canal is None or not canal.disponible():
        for d in job["destinatarios"]:
            actualizar_estado_paciente(d["id"], "error", amb, tabla=t_esp)
            job["fallidos"] += 1
            registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                                d["mensaje"], "error",
                                f"Canal no disponible: {canal.nombre if canal else 'desconocido'}",
                                ambiente=amb, envio_id=envio_id,
                                area_id=esp_id, tabla_pacientes=t_esp, emisor=emisor)
        actualizar_envio_batch(envio_id, amb, fallidos=len(job["destinatarios"]), estado="error")
        job["estado"] = "error"
        job["detalle"] = f"Canal de envío no disponible ({cfg.get('metodo_envio')})"
        return

    # La API oficial comparte el presupuesto del emisor entre campañas.
    # El intervalo fijo se conserva solo para el motor simulado.
    intervalo = (0 if canal.nombre == "api_oficial" else
                 max(0, int(cfg.get("intervalo_ms", 1000))) / 1000)
    total = len(job["destinatarios"])

    bloqueo_base = _restriccion_envio_desarrollo(amb, t_esp)
    if bloqueo_base:
        for d in job["destinatarios"]:
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "telefono": d["telefono"],
                                   "detalle": bloqueo_base})
            registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                                d["mensaje"], "error", bloqueo_base,
                                ambiente=amb, envio_id=envio_id,
                                area_id=esp_id, tabla_pacientes=t_esp, emisor=emisor)
        job["estado"] = "error"
        job["actual"] = ""
        job["detalle"] = bloqueo_base
        actualizar_envio_batch(envio_id, amb, fallidos=total, estado="error")
        return

    if isinstance(canal, MotorApiOficial):
        _procesar_job_api_concurrente(job_id, canal)
        return

    for i, d in enumerate(job["destinatarios"]):
        if job.get("cancelado"):
            job["actual"] = ""
            job["estado"] = "cancelado"
            job["detalle"] = job.get("cancelado_motivo") or "Cancelado por el usuario"
            actualizar_envio_batch(envio_id, amb, enviados=job["enviados"], fallidos=job["fallidos"], estado="cancelado")
            break
        # Si está pausado, esperar (sin enviar) hasta reanudar o cancelar
        while job.get("pausado") and not job.get("cancelado"):
            job["estado"] = "pausado"
            time.sleep(0.5)
        job["estado"] = "en_proceso"
        if job.get("cancelado"):
            job["actual"] = ""
            job["estado"] = "cancelado"
            job["detalle"] = job.get("cancelado_motivo") or "Cancelado por el usuario"
            actualizar_envio_batch(envio_id, amb, enviados=job["enviados"], fallidos=job["fallidos"], estado="cancelado")
            break
        job["actual"] = d["nombre"]

        # Rate limits de Meta: si la cuota de la Graph API está alta (o Meta ya
        # nos frenó), esperar aquí —en tramos, para poder cancelar— y dejar el
        # motivo visible en el progreso, en vez de disparar errores 429.
        if canal.nombre == "api_oficial":
            espera_rl = wa_gobernador.pausa_antes_de_enviar()
            if espera_rl >= 1:
                job["estado"] = "en_proceso"
                job["detalle"] = (f"Esperando por el límite de la API de Meta "
                                  f"(~{int(espera_rl)} s)")
                fin = time.time() + espera_rl
                while time.time() < fin and not job.get("cancelado"):
                    time.sleep(min(1.0, max(0.0, fin - time.time())))
                job["detalle"] = ""

        # Defensa final justo antes de llamar al motor: cubre cambios de entorno
        # o de la lista de pruebas ocurridos mientras el job estaba en cola/pausa.
        if esta_suprimido(d["telefono"]):
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "detalle": "Número suprimido"})
            continue
        if not _paciente_habilitado_antes_de_enviar(
                d["id"], d["telefono"], amb, t_esp or tabla_pacientes(amb), emisor,
                programado_id=job.get("programado_id"), clave_unica=job.get("clave_unica")):
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"],
                                   "detalle": "Paciente no disponible: reserva, baja, envío anterior o registro modificado"})
            continue
        bloqueo_numero = _restriccion_envio_desarrollo(amb, t_esp, d["telefono"])
        if bloqueo_numero:
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "telefono": d["telefono"],
                                   "detalle": bloqueo_numero})
            registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                                d["mensaje"], "error", bloqueo_numero,
                                ambiente=amb, envio_id=envio_id,
                                area_id=esp_id, tabla_pacientes=t_esp, emisor=emisor)
            continue

        # La pausa también se respeta si llegó durante una espera de cuota o
        # las comprobaciones del destinatario, justo antes de llamar al canal.
        while job.get("pausado") and not job.get("cancelado"):
            job["estado"] = "pausado"
            time.sleep(0.5)
        if job.get("cancelado"):
            job["actual"] = ""
            job["estado"] = "cancelado"
            job["detalle"] = job.get("cancelado_motivo") or "Cancelado por el usuario"
            actualizar_envio_batch(envio_id, amb, enviados=job["enviados"], fallidos=job["fallidos"], estado="cancelado")
            break
        job["estado"] = "en_proceso"
        if not _emisor_vigente(emisor):
            job["estado"] = "error"
            job["detalle"] = "El número emisor cambió durante el envío. Se detuvo el lote."
            break
        try:
            resultado = canal.enviar(d["telefono"], d["mensaje"], plantilla=plantilla_datos, variables=d.get("variables"))
            # Unificar: (ok, message_id, error) o (ok, error) según el motor
            if len(resultado) == 3:
                ok, message_id, error = resultado
            else:
                ok, error = resultado
                message_id = None
        except ResultadoEnvioIncierto as e:
            # No avanzar ni reintentar automáticamente: el proveedor pudo
            # aceptar este mensaje antes de perderse la respuesta HTTP.
            log_error(f"procesar_job {job_id}: resultado incierto", e)
            job["estado"] = "error"
            job["actual"] = ""
            job["detalle"] = ("Envío detenido: Meta pudo aceptar un mensaje cuya respuesta "
                              "no se recibió. Revisa el historial de Meta antes de reintentar.")
            break
        except FalloInfraestructuraDespacho as e:
            log_error(f"procesar_job {job_id}: infraestructura de despacho", e)
            job["estado"] = "error"
            job["actual"] = ""
            job["detalle"] = ("Envío detenido: no se pudo verificar el canal o su capacidad. "
                              "Revisa el servidor antes de volver a iniciar el lote.")
            break
        except Exception as e:
            log_error(f"procesar_job {job_id}: fallo enviando", e)
            ok, message_id, error = False, None, f"Error inesperado: {e}"

        if esta_suprimido(d["telefono"]):
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "detalle": "Número suprimido"})
            continue

        actualizar_estado_paciente(d["id"], "enviado" if ok else "error", amb, tabla=t_esp)
        if ok:
            limpiar_interes_paciente(d["id"], amb, tabla=t_esp)

        if ok:
            job["enviados"] += 1
            marcas = job.setdefault("aceptados_ultimos", [])
            marcas.append(time.monotonic())
            while marcas and marcas[0] < marcas[-1] - 60:
                marcas.pop(0)
        else:
            job["fallidos"] += 1
            job["errores"].append({"id": d["id"], "telefono": d["telefono"], "detalle": error})
            message_id = None
            log_error(f"procesar_job {job_id}: envío rechazado: {error}")

        registrar_historial(d["id"], d["nombre"], d["telefono"], clave,
                            d["mensaje"], "enviado" if ok else "error", error,
                            ambiente=amb, envio_id=envio_id,
                            whatsapp_message_id=message_id,
                            area_id=esp_id, tabla_pacientes=t_esp, emisor=emisor)

        if i < total - 1 and intervalo > 0:
            time.sleep(intervalo)

    job["actual"] = ""
    if job.get("estado") not in ("cancelado", "error"):
        job["estado"] = "error" if job["fallidos"] and not job["enviados"] else "completado"
    actualizar_envio_batch(envio_id, amb, enviados=job["enviados"],
                          fallidos=job["fallidos"], invalidos=job.get("invalidos"),
                          estado=job["estado"])


def iniciar_envio(body: EnvioIn, background_tasks: BackgroundTasks,
                  sesion: dict = Depends(exigir("mensajeria"))):
    if not tiene_permiso(sesion, "envio_manual"):
        raise HTTPException(403, detail="No tienes permiso para crear envíos manuales.")
    emisor = _exigir_centro_envio(body.centro)
    lista_id = int(body.lista_reservo_id) if body.lista_reservo_id is not None else None
    lista_reservo = None
    if lista_id is not None:
        if not _es_privilegiado(sesion):
            raise HTTPException(403, detail="Las bases de Reservo son exclusivas de administradores y desarrolladores.")
        if body.area_id is not None:
            raise HTTPException(422, detail="No se puede combinar una base de Reservo con un área.")
        amb = "produccion"
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT id,nombre,clinica_codigo FROM reservo_bases_contacto WHERE id=%s",
                        (lista_id,))
            lista_reservo = cur.fetchone()
        if not lista_reservo:
            raise HTTPException(404, detail="La base de Reservo no existe.")
        if not mismo_centro(emisor["codigo"], lista_reservo["clinica_codigo"]):
            raise HTTPException(422, detail="La base de Reservo solo puede enviarse desde el número de su clínica.")
        t_esp = reservo_pacientes.TABLA_LISTA_RESERVO
        esp = None
        base_job = lista_reservo["nombre"]
    else:
        try:
            amb = entorno_valido(body.ambiente)
        except ValueError:
            raise HTTPException(400, detail=f"Entorno inválido: '{body.ambiente}'")
        t_esp = None
        esp = None
        base_job = None
    _exigir_base_desarrollo(sesion, amb, body.area_id)

    # Desarrollo es un candado global para todos los roles: no se permite
    # apuntar a producción ni a tablas de áreas, que pertenecen a producción.
    entorno_global = config_get("entorno", "desarrollo").strip().lower()
    if entorno_global == "desarrollo" and (amb != "desarrollo" or body.area_id is not None):
        raise HTTPException(
            403,
            detail=("El sistema está en Desarrollo: los envíos masivos solo se permiten "
                    "desde pacientes_dev y a números de prueba."),
        )

    # El usuario normal solo envía a pacientes de su area o a la base
    # de desarrollo; nunca a producción legacy.
    if lista_id is None and sesion.get("rol") == "usuario" and body.area_id is None and amb != "desarrollo":
        raise HTTPException(
            403, detail="Solo puedes enviar a pacientes de tu área o a la base de desarrollo.")

    # Envío a area (Fase 2): tabla única pacientes_<slug>, con
    # autorización estricta (403 si no está asignada). Las reglas de
    # elegibilidad son las de producción (solo pendientes, sin opt-out).
    if lista_id is None and body.area_id is not None:
        esp = _exigir_area(sesion, body.area_id)
        t_esp = esp["nombre_tabla_base"]
    base_job = base_job or t_esp or amb

    # Un solo envío a la vez POR BASE: si ya hay uno en curso en esa misma base
    # (iniciado por este u otro usuario), se rechaza de inmediato con el detalle
    # de quién y qué se envía. Una base con un envío activo no bloquea a la otra.
    with JOBS_LOCK:
        job_en_curso = _envio_en_curso(base_job)
    if job_en_curso is not None:
        raise _error_envio_en_curso(job_en_curso)

    if not body.pacientes and body.pacientes is not None:
        raise HTTPException(400, detail="No se seleccionaron pacientes")

    cfg = leer_config(amb)
    autorizados = _numeros_prueba_editables(amb)

    plantilla = next((p for p in leer_plantillas() if p["id"] == body.plantilla_id), None)
    if plantilla is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if {"nombre_paciente", "nombre_doc"}.intersection(
            variables_del_cuerpo(plantilla.get("texto") or "")):
        raise HTTPException(400, detail="Esta plantilla usa datos del CSV de reagendamiento; "
                            "asígnala en Configuración → Citas atendidas.")
    _exigir_emisor_de_plantilla(plantilla, emisor["codigo"], body.area_id)
    if plantilla.get("especial"):
        raise HTTPException(
            400,
            detail="El mensaje de call center se manda solo, automáticamente, a los pacientes interesados.",
        )
    if plantilla.get("whatsapp_template_status") != "APPROVED":
        raise HTTPException(
            400,
            detail=_mensaje_estado_meta_no_enviable(plantilla.get("whatsapp_template_status")),
        )
    # Aprobación interna previa a Meta: sin ella no sale ningún envío.
    if _aprobacion_plantilla(plantilla) == "pendiente":
        raise HTTPException(
            400,
            detail="Esta plantilla está pendiente de aprobación interna (admin/supervisor): "
                   "no se puede usar hasta que se apruebe.",
        )
    if _aprobacion_plantilla(plantilla) == "rechazada":
        raise HTTPException(
            400,
            detail="Esta plantilla fue rechazada en la revisión interna: no se puede usar.",
        )
    # La plantilla asociada a una area solo se usa en esa area.
    tpl_esp = plantilla.get("area_id")
    if tpl_esp is not None and lista_reservo is None and body.area_id != tpl_esp:
        raise HTTPException(
            400,
            detail="Esta plantilla pertenece a otra área: no se puede usar en este envío.",
        )
    # La muestra de Meta (hello_world) solo se puede probar en desarrollo.
    if _es_plantilla_protegida(plantilla) and (t_esp is not None or amb != "desarrollo"):
        raise HTTPException(
            400,
            detail="La plantilla Hello World es solo una muestra: únicamente se puede enviar a la base de desarrollo.",
        )

    amb_q = "produccion" if t_esp else amb
    with conectar(amb) as conn, conn.cursor() as cur:
        t = t_esp or tabla_pacientes(amb)
        tiene_opt_out = columna_existe(t, "whatsapp_opt_out", amb_q)
        tiene_estado = columna_existe(t, "estado", amb_q)

        base_select = ("SELECT " + expr_select_pacientes(amb_q, tabla=t, incluir_reservas=False)
                       + from_pacientes(amb_q, tabla=t, incluir_reservas=False))

        cond = []
        clave_unica = _clave_unica_envio(body, plantilla, amb)
        params = _parametros_envio_anterior(emisor, clave_unica)
        params["programado_id"] = sesion.get("programado_id") or 0
        cond.append("NOT " + reservas_programadas.existe_reserva_sql(
            reservas_programadas.telefono_sql("p.telefono"), "%(programado_id)s"))
        if body.pacientes:
            params.update({f"pac_{i}": int(pid) for i, pid in enumerate(body.pacientes)})
            cond.append("p.id IN (" + ", ".join(f"%(pac_{i})s" for i in range(len(body.pacientes))) + ")")
        if lista_id is not None:
            cond.extend(("p.lista_id=%(lista_id)s", "p.telefono_valido=1"))
            params["lista_id"] = lista_id
        _filtrar_tratamientos_reservo(cond, params, body.tratamientos, tabla=t, ambiente=amb_q)
        if amb_q != "desarrollo":
            if tiene_estado:
                cond.append("p.estado <> 'error'")
            cond.append(_condicion_sin_envio_anterior(clave_unica=clave_unica))
        if tiene_opt_out:
            cond.append("p.whatsapp_opt_out = 0")
        if columna_existe(t, "respuesta", amb_q):
            cond.append("(p.respuesta IS NULL OR p.respuesta <> 'baja')")
        cur.execute(base_select + (" WHERE " + " AND ".join(cond) if cond else "") + " ORDER BY p.id", params)
        filas = cur.fetchall()

    rechazados: list[dict] = []
    metodo = config_get("metodo_envio") if cola.habilitada else None
    destinatarios: list[dict] = []

    for p in filas:
        telefono_crudo = (p.get("telefono") or "").strip()
        nombre_completo = " ".join(x for x in [p.get("nombre"), p.get("apellido")] if x)

        # Pacientes dados de baja o con opt-out: nunca se les envían mensajes
        if p.get("whatsapp_opt_out") or (p.get("respuesta") or "pendiente") == "baja":
            rechazados.append({"id": p["id"], "nombre": nombre_completo, "telefono": telefono_crudo,
                               "motivo": "Paciente se dio de baja"})
            continue

        telefono = normalizar_telefono(telefono_crudo)
        if telefono is None:
            rechazados.append({"id": p["id"], "nombre": nombre_completo, "telefono": telefono_crudo,
                               "motivo": "Formato de teléfono inválido"})
            actualizar_estado_paciente(p["id"], "error", amb, tabla=t_esp)
            registrar_historial(p["id"], nombre_completo, telefono_crudo, plantilla["clave"],
                                "", "numero_invalido", f"Formato de teléfono inválido: '{telefono_crudo}'",
                                ambiente=amb,
                                area_id=(esp["id"] if esp else None), tabla_pacientes=t_esp)
            continue

        if telefono != telefono_crudo:
            actualizar_telefono(p["id"], telefono, amb, tabla=t_esp)

        if amb == "desarrollo" and telefono not in autorizados:
            rechazados.append({"id": p["id"], "nombre": nombre_completo, "telefono": telefono,
                               "motivo": f"Número no autorizado en base {amb}"})
            registrar_historial(p["id"], nombre_completo, telefono, plantilla["clave"],
                                "", "error", f"Número no autorizado en base {amb}",
                                ambiente=amb)
            continue

        if metodo == "api_oficial":
            # El worker vuelve a leer la ficha por lote y personaliza al enviar.
            destinatarios.append({"id": p["id"], "telefono": telefono})
            continue
        destinatarios.append({
            "id": p["id"],
            "nombre": nombre_completo,
            "telefono": telefono,
            "mensaje": renderizar_mensaje(plantilla["texto"], p),
            "variables": {
                "nombre": p.get("nombre") or "",
                "apellido": p.get("apellido") or "",
            },
        })

    # La cantidad elegida para el envío manual se respeta en cualquier base;
    # el resto queda pendiente para un envío posterior.
    if body.limite is not None and destinatarios:
        n = max(1, min(int(body.limite), len(destinatarios)))
        destinatarios = destinatarios[:n]

    # Messaging limit de Meta: usuarios ÚNICOS contactados (mensajes iniciados
    # por el negocio) en una ventana móvil de 24 h. No se permite superar el
    # cupo diario: si el lote es mayor que los usuarios que quedan disponibles,
    # se recorta (el resto queda pendiente para más adelante).
    aviso_limite = None
    info_limite = _limite_mensajeria_info(amb, emisor["phoneNumberId"])
    if info_limite:
        tier = info_limite["tier"]
        usados = info_limite["usados_24h"]
        disponibles = info_limite["disponibles"]
        if disponibles <= 0:
            raise HTTPException(429, detail=(
                f"Límite diario de WhatsApp alcanzado: en las últimas 24 h ya se contactó a "
                f"{usados} usuarios únicos (límite {tier}). Espera a que avance la ventana de "
                f"24 h o sube el límite en Configuración."))
        if len(destinatarios) > disponibles:
            recortados = len(destinatarios) - disponibles
            destinatarios = destinatarios[:disponibles]
            aviso_limite = (
                f"El límite diario de WhatsApp es {tier} usuarios únicos en 24 h y ya se "
                f"contactó a {usados}: el envío se recortó a {disponibles} mensaje(s). Los "
                f"{recortados} restantes quedan pendientes para más adelante.")

    if not destinatarios:
        # Aunque no salga ningún mensaje, si hubo rechazados se deja constancia
        # del intento en el historial (0 enviados, N inválidos).
        envio_id = None
        if rechazados:
            envio_id = crear_envio_batch((lista_reservo or {}).get("nombre") or t_esp or nombre_base(amb), plantilla["clave"],
                                         plantilla["nombre"], len(rechazados), amb,
                                         usuario=sesion.get("usuario", ""),
                                         area_id=(esp["id"] if esp else None),
                                         tabla_pacientes=t_esp,
                                         programado_id=sesion.get("programado_id"), emisor=emisor,
                                         estado="error", reservo_lista_id=lista_id)
            if envio_id:
                actualizar_envio_batch(envio_id, amb, invalidos=len(rechazados))
                for r in rechazados:
                    estado_rechazo = ("error" if "autorización" in (r.get("motivo") or "").lower()
                                      else "numero_invalido")
                    registrar_historial(r.get("id"), r.get("nombre"), r.get("telefono"),
                                        plantilla["clave"], "", estado_rechazo,
                                        r.get("motivo"), ambiente=amb, envio_id=envio_id,
                                        area_id=(esp["id"] if esp else None),
                                        tabla_pacientes=t_esp)
        return {"iniciado": False, "total": 0,
                "rechazados": _rechazados_visibles(rechazados, t_esp or nombre_base(amb), sesion),
                "requiere_confirmacion": False, "envio_id": envio_id}

    # En producción se requiere confirmación salvo permiso explícito para
    # crear envíos manuales directos (admin/dev lo tienen implícito).
    if _envio_requiere_confirmacion(sesion, "manual", amb):
        correos_sup = _correos_supervisores_decisores(esp["id"], excluir=sesion.get("usuario")) if esp else None
        if esp and not correos_sup:
            raise HTTPException(409, detail="El área necesita otro supervisor con permiso de aprobación y correo configurado.")
        solicitud_id = uuid.uuid4().hex
        secreto_decision = secrets.token_hex(32)
        token = f"{solicitud_id}.{secreto_decision}"
        envio_id = crear_envio_batch((lista_reservo or {}).get("nombre") or t_esp or nombre_base(amb), plantilla["clave"], plantilla["nombre"],
                                     len(destinatarios) + len(rechazados), amb,
                                     usuario=sesion.get("usuario", ""),
                                     area_id=(esp["id"] if esp else None),
                                     tabla_pacientes=t_esp, emisor=emisor, estado="pendiente",
                                     reservo_lista_id=lista_id)
        PENDIENTES[solicitud_id] = {
            "secreto_decision": secreto_decision,
            "emisor": emisor,
            "ambiente": amb,
            "base": base_job,
            "metodo": metodo,
            "area_id": (esp["id"] if esp else None),
            "tabla_area": t_esp,
            "plantilla": plantilla,
            "clave_unica": clave_unica,
            "destinatarios": destinatarios,
            "rechazados": rechazados,
            "estado": "pendiente",
            "job_id": None,
            "envio_id": envio_id,
            "creado": time.time(),
            "usuario": sesion.get("usuario", ""),
            "nombre_enviador": sesion.get("nombre", "Usuario"),
        }
        if envio_id:
            actualizar_envio_batch(envio_id, amb, invalidos=len(rechazados))
            for r in rechazados:
                estado_rechazo = ("error" if "autorización" in (r.get("motivo") or "").lower()
                                  else "numero_invalido")
                registrar_historial(r.get("id"), r.get("nombre"), r.get("telefono"),
                                    plantilla["clave"], "", estado_rechazo,
                                    r.get("motivo"), ambiente=amb, envio_id=envio_id,
                                    area_id=(esp["id"] if esp else None),
                                    tabla_pacientes=t_esp)
        nombre_sol = (sesion.get("nombre") or "").strip()
        correo_sol = (sesion.get("usuario") or "").strip()
        if nombre_sol and correo_sol and nombre_sol.lower() != correo_sol.lower():
            solicitante = f"{nombre_sol} ({correo_sol})"
        else:
            solicitante = nombre_sol or correo_sol or "usuario desconocido"
        correo_enviado = _enviar_correo_confirmacion(token, len(destinatarios), plantilla["nombre"], plantilla["texto"],
                                    amb, plantilla["clave"], solicitante,
                                    destinos_extra=correos_sup,
                                    area_nombre=(esp["nombre_visible"] if esp else ""),
                                    cupo_meta=info_limite)
        return {"requiere_confirmacion": True, "solicitud_id": solicitud_id, "total": len(destinatarios),
                "ambiente": amb,
                "rechazados": _rechazados_visibles(rechazados, t_esp or nombre_base(amb), sesion),
                "aviso_limite_mensajeria": aviso_limite, "correo_enviado": correo_enviado}

    envio_id = crear_envio_batch((lista_reservo or {}).get("nombre") or t_esp or nombre_base(amb), plantilla["clave"], plantilla["nombre"],
                                 len(destinatarios) + len(rechazados), amb,
                                 usuario=sesion.get("usuario", ""),
                                 area_id=(esp["id"] if esp else None),
                                 tabla_pacientes=t_esp,
                                 programado_id=sesion.get("programado_id"), emisor=emisor,
                                 reservo_lista_id=lista_id)
    if envio_id:
        actualizar_envio_batch(envio_id, amb, invalidos=len(rechazados))
        for r in rechazados:
            estado_rechazo = ("error" if "autorización" in (r.get("motivo") or "").lower()
                              else "numero_invalido")
            registrar_historial(r.get("id"), r.get("nombre"), r.get("telefono"),
                                plantilla["clave"], "", estado_rechazo,
                                r.get("motivo"), ambiente=amb, envio_id=envio_id,
                                area_id=(esp["id"] if esp else None),
                                tabla_pacientes=t_esp)

    job_id = uuid.uuid4().hex[:8]
    # Chequeo atómico: entre el chequeo rápido de arriba y acá pudo arrancar
    # otro envío EN ESTA MISMA BASE; bajo el lock se vuelve a verificar y se
    # reserva el job.
    with JOBS_LOCK:
        job_en_curso = _envio_en_curso(base_job)
        if job_en_curso is not None:
            raise _error_envio_en_curso(job_en_curso)
        JOBS[job_id] = {
            "emisor": emisor,
            "estado": "en_proceso",
            "total": len(destinatarios),
            "enviados": 0,
            "invalidos": len(rechazados),
            "aceptados_ultimos": [],
            "fallidos": 0,
            "actual": "",
            "errores": [],
            "detalle": "",
            "ambiente": amb,
            "base": base_job,
            "metodo": metodo,
            "area_id": (esp["id"] if esp else None),
            "tabla_area": t_esp,
            "plantilla": plantilla,
            "clave_unica": clave_unica,
            "destinatarios": destinatarios,
            "envio_id": envio_id,
            "programado_id": sesion.get("programado_id"),
            "pausado": False,
            "usuario": sesion.get("usuario", ""),
            "nombre_enviador": sesion.get("nombre", "Usuario"),
        }

    _encolar_o_iniciar(job_id, background_tasks)
    return {"requiere_confirmacion": False, "iniciado": True, "job_id": job_id, "total": len(destinatarios),
            "ambiente": amb,
            "rechazados": _rechazados_visibles(rechazados, t_esp or nombre_base(amb), sesion),
            "aviso_limite_mensajeria": aviso_limite}


def estado_solicitud(token: str, sesion: dict = Depends(sesion_actual)):
    pend = PENDIENTES.get(token)
    if not pend or pend["usuario"] != sesion.get("usuario"):
        raise HTTPException(404, detail="Solicitud no encontrada")
    return {"solicitud_id": token, "estado": pend["estado"], "total": len(pend["destinatarios"]),
            "job_id": pend.get("job_id"), "ambiente": pend["ambiente"],
            "comentario": pend.get("comentario", "")}


def _pendiente_decision_manual(token: str):
    seguimiento, separador, secreto = token.partition(".")
    if not separador or not re.fullmatch(r"[0-9a-f]{64}", secreto):
        return None
    pend = PENDIENTES.get(seguimiento)
    if pend and secrets.compare_digest(pend.get("secreto_decision", ""), secreto):
        return pend
    return None


def _formulario_decision_manual(token: str, confirmar: bool):
    pend = _pendiente_decision_manual(token)
    if not pend:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    if pend["estado"] == "rechazado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue rechazado</h2></body></html>")
    if pend["estado"] == "confirmado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue confirmado y está en proceso</h2></body></html>")
    total = len(pend["destinatarios"])
    plantilla = _html.escape(pend["plantilla"]["nombre"])
    aviso = "<p>Incluye pacientes pendientes y enviados que no hayan recibido esta plantilla de la clínica, salvo la excepción de números de prueba.</p>" if pend.get("clave_unica") else ""
    accion = "Confirmar envío" if confirmar else "Rechazar envío"
    comentario = "" if confirmar else '<label>Comentario opcional <textarea name="comentario" maxlength="255"></textarea></label>'
    return HTMLResponse(f"""
<html><head><meta charset='utf-8'><title>{accion}</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1); text-align:left;'>
<h2>{accion}</h2>
<p><strong>{total} mensajes</strong> de la plantilla <strong>{plantilla}</strong>.</p>{aviso}
<p><a href="/login.html" target="_blank" rel="noopener noreferrer">Inicia sesión en SNW</a> con tu cuenta autorizada y vuelve a esta ventana.</p>
<form id="decision" method="POST">
  {comentario}
  <button type="submit">{accion}</button>
</form>
<p id="resultado" role="status"></p>
</div>
<script src="/js/decision-envio.js" defer></script>
</body></html>
""", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def formulario_rechazo(token: str):
    return _formulario_decision_manual(token, False)


def formulario_confirmacion(token: str):
    return _formulario_decision_manual(token, True)


def rechazar_envio(token: str, comentario: str = Form(""), sesion: dict = Depends(sesion_actual)):
    pend = _pendiente_decision_manual(token)
    if not pend:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    _exigir_prog_decisor(sesion, pend)
    if pend["usuario"] == sesion.get("usuario"):
        raise HTTPException(403, detail="La solicitud debe decidirla otra cuenta autorizada.")
    if pend["estado"] == "rechazado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue rechazado</h2></body></html>")
    if pend["estado"] == "confirmado":
        raise HTTPException(409, detail="El envío ya fue confirmado.")
    comentario = (comentario or "").strip()
    if len(comentario) > 255:
        return HTMLResponse(
            "<html><body style='font-family:Arial; text-align:center; padding:40px;'>"
            "<h3>El comentario no puede superar los 255 caracteres.</h3>"
            "<p style='color:#66757f;'>Vuelve atrás e intenta de nuevo con un comentario más corto.</p>"
            "</body></html>", status_code=422)
    with JOBS_LOCK:
        if pend["estado"] != "pendiente":
            raise HTTPException(409, detail="La solicitud ya fue decidida.")
        pend["estado"] = "rechazado"
        pend["comentario"] = comentario
    envio_id = pend.get("envio_id")
    if envio_id:
        amb = pend["ambiente"]
        # El batch NO se borra: queda en el historial como «rechazado» con el
        # comentario del supervisor y sin ningún mensaje enviado.
        try:
            with conectar(amb) as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE envios SET estado = 'rechazado', comentario = %s WHERE id = %s",
                    (comentario[:255] or None, envio_id),
                )
                conn.commit()
        except Exception as e:
            log_error(f"rechazar_envio: no se pudo marcar el batch {envio_id}", e)
    return HTMLResponse("""
<html><head><meta charset='utf-8'><title>Envío rechazado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1);'>
<h2 style='color:#b23b37; margin-top:0;'>Envío rechazado</h2>
<p>El envío fue rechazado y se notificó al usuario que lo solicitó.</p>
<p style='color:#66757f; font-size:14px;'>Puedes cerrar esta ventana.</p>
</div>
</body></html>
""")


def confirmar_envio(token: str, background_tasks: BackgroundTasks, sesion: dict = Depends(sesion_actual)):
    pend = _pendiente_decision_manual(token)
    if not pend:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    _exigir_prog_decisor(sesion, pend)
    if pend["usuario"] == sesion.get("usuario"):
        raise HTTPException(403, detail="La solicitud debe decidirla otra cuenta autorizada.")
    if pend["estado"] == "confirmado":
        return HTMLResponse(f"<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue confirmado</h2><p>Job: {pend.get('job_id')}</p></body></html>")
    if pend["estado"] == "rechazado":
        raise HTTPException(409, detail="El envío ya fue rechazado.")
    if not _emisor_vigente(pend.get("emisor")):
        return HTMLResponse("<html><body><h2>Envío bloqueado</h2><p>El número emisor cambió o dejó de estar disponible. Crea un nuevo envío.</p></body></html>", status_code=409)
    if pend["ambiente"] == "desarrollo" and pend.get("area_id") is None:
        cuenta = usuario_buscar((pend.get("usuario") or "").strip().lower()) or {}
        if cuenta.get("rol") not in ROLES_PRIVILEGIADOS:
            return HTMLResponse(
                "<html><body><h2>Envío bloqueado</h2><p>La base de desarrollo es exclusiva de administradores y desarrolladores.</p></body></html>",
                status_code=403,
            )
    job_id = uuid.uuid4().hex[:8]
    # Un solo envío a la vez POR BASE: si mientras la solicitud esperaba
    # confirmación arrancó otro envío en esa misma base (de la misma u otra
    # solicitud), se rechaza la confirmación y se muestra al supervisor quién y
    # qué está en curso. Una base libre no bloquea a la otra.
    with JOBS_LOCK:
        if pend["estado"] != "pendiente":
            raise HTTPException(409, detail="La solicitud ya fue decidida.")
        job_en_curso = _envio_en_curso(pend.get("base", pend["ambiente"]))
        if job_en_curso is not None:
            exc = _error_envio_en_curso(job_en_curso)
            detalle = _html.escape(exc.detail)
            return HTMLResponse(f"""
<html><head><meta charset='utf-8'><title>Envío no confirmado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1);'>
<h2 style='color:#b23b37; margin-top:0;'>Ya hay un envío en curso</h2>
<p>{detalle}</p>
<p style='color:#66757f; font-size:14px;'>Puedes cerrar esta ventana e intentar confirmarlo de nuevo cuando el envío termine.</p>
</div>
</body></html>
""", status_code=409)
        pend["estado"] = "confirmado"
        pend["job_id"] = job_id
        JOBS[job_id] = {
            "emisor": pend.get("emisor"),
            "estado": "en_proceso",
            "total": len(pend["destinatarios"]),
            "enviados": 0,
            "invalidos": len(pend.get("rechazados") or []),
            "aceptados_ultimos": [],
            "fallidos": 0,
            "actual": "",
            "errores": [],
            "detalle": "",
            "ambiente": pend["ambiente"],
            "base": pend.get("base", pend["ambiente"]),
            "metodo": pend.get("metodo"),
            "area_id": pend.get("area_id"),
            "tabla_area": pend.get("tabla_area"),
            "plantilla": pend["plantilla"],
            "clave_unica": pend.get("clave_unica"),
            "destinatarios": pend["destinatarios"],
            "envio_id": pend.get("envio_id"),
            "pausado": False,
            "usuario": pend.get("usuario", ""),
            "nombre_enviador": pend.get("nombre_enviador", "Usuario"),
        }
    actualizar_envio_batch(pend.get("envio_id"), pend["ambiente"], estado="en_proceso")
    _encolar_o_iniciar(job_id, background_tasks)
    return HTMLResponse(f"""
<html><head><meta charset='utf-8'><title>Envío confirmado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1);'>
<h2 style='color:#128c7e; margin-top:0;'>&#10003; Envío confirmado</h2>
<p>Se iniciará el envío de <strong>{len(pend['destinatarios'])} mensajes</strong><br>plantilla <strong>{_html.escape(pend['plantilla']['nombre'])}</strong>.</p>
<p style='color:#66757f; font-size:14px;'>Puedes cerrar esta ventana. El sistema continuará automáticamente.</p>
</div>
</body></html>
""")


def _clave_unica_envio(body, plantilla, ambiente):
    """Permite otros envíos previos, manteniendo el bloqueo de la misma plantilla."""
    if not body.incluir_otras_plantillas:
        return None
    clave = (plantilla or {}).get("clave")
    if ambiente != "produccion" or not clave or not clave.strip():
        raise HTTPException(422, detail="Elige una plantilla y una base de producción.")
    return clave


def _condicion_sin_envio_anterior(telefono_normalizado: str | None = None, *,
                                   clave_unica: str | None = None, colacion="utf8mb4_unicode_ci") -> str:
    """Excluye envíos previos de la misma clínica, salvo a números de prueba."""
    parametro = telefono_normalizado is not None
    if not parametro:
        telefono_normalizado = reservas_programadas.telefono_sql("p.telefono")
    # Mantener la columna indexada intacta; la colación explícita evita conflictos
    # entre tablas creadas con distintas configuraciones de MySQL.
    comparable = f"CONVERT(({telefono_normalizado}) USING utf8mb4) COLLATE utf8mb4_unicode_ci"
    # Un valor enlazado hereda la colación del índice. Forzar otra colación
    # puede provocar un recorrido completo del historial por cada paciente.
    destino = telefono_normalizado if parametro else (
        f"CONVERT(({telefono_normalizado}) USING {colacion.split('_')[0]}) COLLATE {colacion}")
    # Ante un envío sin clave identificable, conservar el bloqueo.
    filtro_clave = ("AND (le.plantilla_clave IS NULL OR le.plantilla_clave='' "
                    "OR le.plantilla_clave=%(clave_unica)s) " if clave_unica else "")
    estados = "p.estado IN ('pendiente','enviado') AND " if clave_unica else ""
    return (f"{estados}(FIND_IN_SET({comparable}, "
            "CONVERT(%(numeros_prueba)s USING utf8mb4) COLLATE utf8mb4_unicode_ci"
            ") > 0 OR NOT EXISTS (SELECT 1 FROM log_envios le WHERE le.numero_telefono = "
            f"{destino} "
            "AND le.envio_id IS NOT NULL AND le.estado_envio='enviado' "
            "AND le.whatsapp_message_id IS NOT NULL AND COALESCE(le.estado_whatsapp,'') <> 'failed' "
            f"{filtro_clave}AND (le.centro_codigo=%(centro_envio_anterior)s OR "
            "(le.wa_phone_id=%(phone_envio_anterior)s AND %(phone_envio_anterior)s <> ''))))")


def _parametros_envio_anterior(emisor: dict | None, clave_unica=None) -> dict:
    return {"clave_unica": clave_unica, "centro_envio_anterior": (emisor or {}).get("codigo") or "",
            "phone_envio_anterior": (emisor or {}).get("phoneNumberId") or "",
            "numeros_prueba": ",".join(sorted(
                _numeros_prueba_editables("desarrollo") |
                _numeros_prueba_editables("produccion")
            ))}


class DestinosIn(BaseModel):
    incluir_otras_plantillas: bool = False
    ambiente: str = "produccion"
    plantilla_id: int | None = None
    area_id: int | None = None
    fecha: str | None = None
    prevision_programado: bool = False
    programado_para: str | None = None
    centro: str | None = None
    reservo_lista_id: int | None = None
    tratamientos: list[str] = Field(default_factory=list, max_length=50)


def _filtrar_tratamientos_reservo(condiciones, parametros, tratamientos, *, tabla, ambiente):
    if tratamientos and not columna_existe(tabla, "tratamiento_ultima_atencion", ambiente):
        raise HTTPException(422, detail="Esta base no admite el filtro de tratamientos.")
    filtros = []
    for indice, nombre in enumerate(tratamientos):
        clave = f"tratamiento_{indice}"
        parametros[clave] = f", {nombre}, "
        filtros.append(f"LOCATE(%({clave})s, CONCAT(', ', p.tratamiento_ultima_atencion, ', ')) > 0")
    if filtros:
        condiciones.append("(" + " OR ".join(filtros) + ")")


def _contar_elegibles_tabla(t: str, amb_q: str, amb: str,
                            reservo_lista_id: int | None = None, emisor: dict | None = None,
                            tratamientos=(), *, clave_unica=None) -> tuple[int, int, int]:
    """(total, elegibles, reservados) de una tabla. Producción excluye errores y envíos previos;
    desarrollo permite reenviar sin importar estado, siempre entre números de prueba."""
    with conectar(amb) as conn, conn.cursor() as cur:
        lista_reservo = t == reservo_pacientes.TABLA_LISTA_RESERVO
        if lista_reservo and reservo_lista_id is None:
            raise ValueError("Falta identificar la lista de contactos Reservo.")
        where_lista = " WHERE lista_id=%s" if lista_reservo else ""
        args_lista = (reservo_lista_id,) if lista_reservo else ()
        cur.execute(f"SELECT COUNT(*) AS total FROM {t}" + where_lista, args_lista)
        total = int((cur.fetchone() or {}).get("total") or 0)
        conds = []
        es_desarrollo = entorno_valido(amb) == "desarrollo"
        if lista_reservo:
            conds.append("p.telefono_valido=1")
        if not es_desarrollo and columna_existe(t, "estado", amb_q):
            conds.append("p.estado <> 'error'")
        if columna_existe(t, "whatsapp_opt_out", amb_q):
            conds.append("p.whatsapp_opt_out = 0")
        if columna_existe(t, "respuesta", amb_q):
            conds.append("(p.respuesta IS NULL OR p.respuesta <> 'baja')")
        if lista_reservo:
            conds.insert(0, "p.lista_id=%(lista_id)s")
        parametros = {"lista_id": reservo_lista_id}
        if not es_desarrollo and emisor:
            parametros.update(_parametros_envio_anterior(emisor, clave_unica))
            # Convertir el teléfono del paciente, nunca la columna indexada del historial.
            cur.execute("SHOW FULL COLUMNS FROM log_envios LIKE 'numero_telefono'")
            colacion = (cur.fetchone() or {}).get("Collation") or "utf8mb4_unicode_ci"
            if not re.fullmatch(r"[a-zA-Z0-9]+_[a-zA-Z0-9_]+", colacion):
                colacion = "utf8mb4_unicode_ci"
            conds.append(_condicion_sin_envio_anterior(clave_unica=clave_unica, colacion=colacion))
        _filtrar_tratamientos_reservo(conds, parametros, tratamientos, tabla=t, ambiente=amb_q)
        seleccion = ("p.telefono, activos.tel IS NOT NULL AS reservado" if es_desarrollo
                     else "COUNT(*) AS elegibles, COUNT(activos.tel) AS reservados")
        cur.execute(
            f"SELECT {seleccion} FROM {t} p"
            + reservas_programadas.unir_reservas_para_cupo_sql()
            + (" WHERE " + " AND ".join(conds) if conds else ""),
            parametros,
        )
        if not es_desarrollo:
            conteo = cur.fetchone()
            return total, int(conteo["elegibles"]), int(conteo["reservados"])
        autorizados = _numeros_prueba_editables("desarrollo")
        filas = [r for r in cur.fetchall() if normalizar_telefono(r.get("telefono") or "") in autorizados]
        return total, len(filas), sum(bool(r["reservado"]) for r in filas)



def contar_destinatarios(body: DestinosIn, sesion: dict = Depends(exigir("mensajeria"))):
    lista_id = int(body.reservo_lista_id) if body.reservo_lista_id is not None else None
    lista_reservo = None
    if lista_id is not None:
        if not _es_privilegiado(sesion):
            raise HTTPException(403, detail="Las bases de Reservo son exclusivas de administradores y desarrolladores.")
        if body.area_id is not None:
            raise HTTPException(422, detail="No se puede combinar una base de Reservo con un área.")
        amb = "produccion"
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT id,nombre,clinica_codigo FROM reservo_bases_contacto WHERE id=%s",
                        (lista_id,))
            lista_reservo = cur.fetchone()
        if not lista_reservo:
            raise HTTPException(404, detail="La base de Reservo no existe.")
    else:
        try:
            amb = entorno_valido(body.ambiente)
        except ValueError:
            raise HTTPException(400, detail=f"Entorno inválido: '{body.ambiente}'")
    _exigir_base_desarrollo(sesion, amb, body.area_id)
    plantilla_preview = None
    if body.plantilla_id is not None:
        plantilla_preview = next((p for p in leer_plantillas()
                                  if p["id"] == body.plantilla_id), None)
        if plantilla_preview is None:
            raise HTTPException(404, detail="Plantilla no encontrada")
        _exigir_emisor_de_plantilla(plantilla_preview, body.centro, body.area_id)
        if lista_reservo and not mismo_centro(body.centro, lista_reservo["clinica_codigo"]):
            raise HTTPException(422, detail="La lista solo puede enviarse desde el número de su clínica.")

    esp = None
    if lista_reservo:
        esp = None
        t = reservo_pacientes.TABLA_LISTA_RESERVO
        amb_q = "produccion"
    elif body.area_id is not None:
        esp = _exigir_area(sesion, body.area_id)
        t = esp["nombre_tabla_base"]
        amb_q = "produccion"
    else:
        t = tabla_pacientes(amb)
        amb_q = amb
    if body.programado_para:
        try:
            datetime.datetime.strptime(body.programado_para, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise HTTPException(422, detail="Fecha y hora de envío inválidas.")
    emisor_elegibilidad = resolver_centro(body.centro) if body.centro in catalogo_centros() else None
    if body.incluir_otras_plantillas and not emisor_elegibilidad:
        raise HTTPException(422, detail="Selecciona el centro emisor de la plantilla.")
    total, elegibles, reservados = _contar_elegibles_tabla(
        t, amb_q, amb, lista_id, emisor_elegibilidad, body.tratamientos,
        clave_unica=_clave_unica_envio(body, plantilla_preview, amb))
    libres = max(0, elegibles - reservados)

    costo = None
    # La estimación se muestra a administradores, desarrolladores y supervisores;
    # un usuario normal no la recibe aunque pueda consultar destinatarios.
    puede_ver_costo = _es_privilegiado(sesion) or sesion.get("rol") == "supervisor"
    if plantilla_preview is not None and puede_ver_costo:
        costo = _costo_estimado_por_clave(plantilla_preview.get("clave", ""), libres)

    aplica_limite_meta = (
        amb == "produccion" and config_get("metodo_envio", "").strip() == "api_oficial"
    )
    phone_id_preview = (emisor_elegibilidad or {}).get("phoneNumberId")
    info_limite = (None if body.prevision_programado or not phone_id_preview
                   else _limite_mensajeria_aviso(amb, phone_id_preview))
    if body.fecha:
        try:
            fecha_cupo = datetime.date.fromisoformat(body.fecha)
        except ValueError:
            raise HTTPException(422, detail="Fecha inválida para calcular el límite diario.")
        info_fecha = (_limite_mensajeria_fecha(fecha_cupo, phone_id_preview)
                      if aplica_limite_meta and phone_id_preview else None)
        if info_fecha is not None:
            info_limite = info_fecha

    return {
        "total": total,
        "pendientes": elegibles,
        "reservados": reservados,
        "libres": libres,
        "base_datos": ((lista_reservo or {}).get("nombre") if lista_reservo
                       else t if esp else nombre_base(amb)),
        "reservo_lista_id": lista_id,
        "tratamientos": (reservo_pacientes.tratamientos_base(lista_id, tabla=t)
                         if columna_existe(t, "tratamiento_ultima_atencion", amb_q) else []),
        "area_id": (esp["id"] if esp else None),
        "costo": costo,
        "limite_mensajeria": info_limite,
    }


def estado_job(job_id: str, sesion: dict = Depends(exigir("mensajeria"))):
    job = JOBS.get(job_id) or cola.consultar(job_id).get(job_id)
    if job is None:
        raise HTTPException(404, detail="Envío no encontrado")
    if job.get("ambiente") == "desarrollo" and job.get("area_id") is None:
        _exigir_base_desarrollo(sesion, "desarrollo")

    respuesta = {k: v for k, v in job.items()
                 if k not in ("destinatarios", "actual", "errores", "aceptados_ultimos")}
    marcas = [t for t in (job.get("aceptados_ultimos") or [])
              if t >= time.monotonic() - 60]
    if "velocidad_mps" in job:
        velocidad = job["velocidad_mps"]
        respuesta["eta_segundos"] = round(max(0,job["total"]-job["enviados"]-job["fallidos"])/velocidad) if velocidad else None
    elif len(marcas) >= 2 and job.get("estado") == "en_proceso":
        segundos = max(1, marcas[-1] - marcas[0])
        velocidad = (len(marcas) - 1) / segundos
        respuesta["velocidad_mps"] = round(velocidad, 1)
        pendientes = max(0, job["total"] - job["enviados"] - job["fallidos"])
        respuesta["eta_segundos"] = round(pendientes / velocidad) if velocidad > 0 else None
    else:
        respuesta["velocidad_mps"] = None
        respuesta["eta_segundos"] = None
    if respuesta.get("estado") == "error":
        incierto = "Resultado incierto. Comprueba la entrega en Meta antes de reenviar."
        if respuesta.get("detalle") != incierto:
            respuesta["detalle"] = "Error interno del envío. Revisa el registro del servidor."
    return respuesta


def _aceptados_job_ultimo_segundo(job: dict | None, ahora: float) -> int:
    """Mensajes aceptados por Meta en los últimos 1 s de un envío activo."""
    if not job or job.get("estado") != "en_proceso":
        return 0
    if "segundo" in job:
        return job["segundo"]
    return sum(ahora - 1 < t <= ahora for t in job.get("aceptados_ultimos") or ())


def _ritmo_job_10s(job: dict | None, ahora: float) -> float:
    if not job or job.get("estado") != "en_proceso":
        return 0.0
    if "velocidad_mps" in job:
        return job["velocidad_mps"]
    return sum(ahora - 10 < marca <= ahora for marca in job.get("aceptados_ultimos") or ()) / 10


def envios_en_progreso(sesion: dict = Depends(exigir("mensajeria")), response: Response = None):
    """Jobs manuales, programados activos y lotes de reagendamiento iniciados.

    Visibilidad: admin/dev/supervisor todo; usuario solo lo suyo y su área.
    Reagendamientos: solo admin/dev, como la gestión de sus pacientes.
    """
    if response is not None:
        response.headers["X-SNW-Progreso"] = str(limites.valor(config_all(), "progreso_segundos"))
    ver_todo = _es_privilegiado(sesion) or sesion.get("rol") == "supervisor"
    yo = (sesion.get("usuario") or "").strip().lower()
    mias = set(sesion.get("area_ids") or [])
    ahora_mono = time.monotonic()

    items = []
    with JOBS_LOCK:
        jobs = {jid: dict(j) for jid, j in JOBS.items() if j.get("estado") in ESTADOS_ENVIO_EN_CURSO}
    jobs.update(cola.consultar())
    areas_jobs = sorted({j["area_id"] for j in jobs.values() if j.get("area_id") is not None})
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT p.*, a.nombre_visible AS area_nombre FROM envios_programados p"
            " LEFT JOIN areas a ON a.id=p.area_id"
            " WHERE p.estado IN ('aprobado', 'enviando')"
            " ORDER BY p.programado_para, p.id"
        )
        prog_vivos = cur.fetchall()
        nombres_areas = {f["area_id"]: f["area_nombre"] or "" for f in prog_vivos if f.get("area_id") is not None}
        faltantes = [ident for ident in areas_jobs if ident not in nombres_areas]
        if faltantes:
            marcadores = ", ".join("%s" for _ in faltantes)
            cur.execute(f"SELECT id, nombre_visible FROM areas WHERE id IN ({marcadores})", tuple(faltantes))
            nombres_areas.update({f["id"]: f["nombre_visible"] for f in cur.fetchall()})
    centros = catalogo_centros(incluir_inactivas=True) if prog_vivos or _es_privilegiado(sesion) else {}
    jobs_reclamados: set[str] = set()
    for f in prog_vivos:
        if not _prog_visible(sesion, f):
            continue
        if not ver_todo and (f.get("creador") or "").strip().lower() != yo \
                and (f.get("area_id") is None or f["area_id"] not in mias):
            continue
        if f.get("job_id"):
            jobs_reclamados.add(str(f["job_id"]))
        total = enviados = fallidos = 0
        estado = f.get("estado") or ""
        vivo = jobs.get(f.get("job_id"))
        if vivo:
            total, enviados, fallidos = vivo.get("total", 0), vivo.get("enviados", 0), vivo.get("fallidos", 0)
            estado = vivo.get("estado") or estado
        items.append({
            "origen": "programado", "id": f["id"], "job_id": f.get("job_id") or "",
            "centro_codigo": f.get("centro_codigo"),
            "centro": centros.get(f.get("centro_codigo"), "Emisor histórico no identificado"),
            "numero_emisor": f.get("numero_emisor"),
            "puede_cancelar": _puede_cancelar_programado(f, sesion),
            "puede_pausar": bool(vivo and _puede_controlar_job(sesion, vivo)),
            "plantilla": f.get("plantilla_nombre") or "", "estado": estado,
            "total": total, "enviados": enviados, "fallidos": fallidos,
            "aceptados_ultimo_segundo": _aceptados_job_ultimo_segundo(vivo, ahora_mono),
            "ritmo_mps_10s": _ritmo_job_10s(vivo, ahora_mono),
            "quien_envio": f.get("creador_nombre") or f.get("creador") or "",
            "quien_aprobo": f.get("decidido_por") or "",
            "base": f.get("tabla") or "", "area": f.get("area_nombre") or "",
            "programado_para": f["programado_para"].strftime("%d-%m-%Y %H:%M") if f.get("programado_para") else "",
        })

    for job_id, job in jobs.items():
        if job.get("ambiente") == "desarrollo" and job.get("area_id") is None \
                and not _es_privilegiado(sesion):
            continue
        if str(job_id) in jobs_reclamados:
            continue  # ya sale con su tag programado
        if not ver_todo and (job.get("usuario") or "").strip().lower() != yo \
                and job.get("area_id") not in mias:
            continue
        items.append({
            "origen": "manual", "id": None, "job_id": job_id,
            "centro_codigo": (job.get("emisor") or {}).get("codigo"),
            "centro": (job.get("emisor") or {}).get("nombre") or "Emisor histórico no identificado",
            "numero_emisor": (job.get("emisor") or {}).get("phoneNumber"),
            "puede_cancelar": _puede_controlar_job(sesion, job),
            "puede_pausar": _puede_controlar_job(sesion, job),
            "plantilla": (job.get("plantilla") or {}).get("nombre") or "",
            "estado": job.get("estado"),
            "total": job.get("total", 0), "enviados": job.get("enviados", 0),
            "fallidos": job.get("fallidos", 0),
            "aceptados_ultimo_segundo": _aceptados_job_ultimo_segundo(job, ahora_mono),
            "ritmo_mps_10s": _ritmo_job_10s(job, ahora_mono),
            "quien_envio": job.get("nombre_enviador") or job.get("usuario") or "",
            "quien_aprobo": "",
            "base": job.get("base", job.get("ambiente")) or "",
            "area": nombres_areas.get(job.get("area_id"), ""), "programado_para": "",
        })
    # Reagendamientos no utilizan JOBS: su avance vive en tablas compartidas.
    # Mantener la misma visibilidad que la gestión de pacientes de reagendamiento.
    if _es_privilegiado(sesion):
        for lote in reagendar_batches.en_progreso():
            items.append({
                "origen": "reagendamiento", "id": lote["id"], "job_id": "",
                "centro_codigo": lote["centro_codigo"],
                "centro": centros.get(lote["centro_codigo"], "Emisor histórico no identificado"),
                "numero_emisor": lote["numero_emisor"],
                "puede_cancelar": False, "puede_pausar": False,
                "plantilla": lote["plantilla_nombre"] or "",
                "estado": "en_proceso", "total": lote["total_pacientes"],
                "enviados": lote["enviados"], "fallidos": lote["fallidos"],
                "invalidos": lote["invalidos"],
                "quien_envio": "", "quien_aprobo": "",
                "base": f"Reagendamientos · Carga #{lote['lote_id']}",
                "area": "", "programado_para": "",
            })
    return items


def _puede_controlar_job(sesion: dict, job: dict) -> bool:
    if not tiene_permiso(sesion, "envios_cancelar"):
        return False
    if _es_privilegiado(sesion):
        return True
    area_id = job.get("area_id")
    if area_id is not None and area_id not in (sesion.get("area_ids") or []):
        return False
    return (sesion.get("usuario") or "").strip().lower() == (job.get("usuario") or "").strip().lower()


def cancelar_job(job_id: str, sesion: dict = Depends(exigir("envios_cancelar"))):
    job = JOBS.get(job_id) or cola.consultar(job_id).get(job_id)
    if job is None:
        raise HTTPException(404, detail="Envío no encontrado")
    if not _puede_controlar_job(sesion, job):
        raise HTTPException(403, detail="No puedes cancelar este envío.")
    if job.get("ambiente") == "desarrollo" and job.get("area_id") is None:
        _exigir_base_desarrollo(sesion, "desarrollo")
    if job.get("estado") in ("completado", "cancelado", "error"):
        return {"ok": False, "estado": job.get("estado"), "detail": "El envío ya finalizó"}
    if job_id not in JOBS:
        cola.controlar(job_id, "cancelar")
    job["cancelado"] = True
    return {"ok": True, "estado": "cancelado"}


def pausar_job(job_id: str, sesion: dict = Depends(exigir("envios_cancelar"))):
    with JOBS_LOCK:
        job = JOBS.get(job_id) or cola.consultar(job_id).get(job_id)
        if job is None:
            raise HTTPException(404, detail="Envío no encontrado")
        if not _puede_controlar_job(sesion, job):
            raise HTTPException(403, detail="No puedes pausar este envío.")
        if job.get("ambiente") == "desarrollo" and job.get("area_id") is None:
            _exigir_base_desarrollo(sesion, "desarrollo")
        if job.get("estado") in ("completado", "cancelado", "error"):
            return {"ok": False, "estado": job.get("estado"), "detail": "El envío ya finalizó"}
        if job_id not in JOBS:
            cola.controlar(job_id, "pausa")
        job["pausado"] = True
        job["estado"] = "pausado"
    return {"ok": True, "estado": "pausado"}


def reanudar_job(job_id: str, sesion: dict = Depends(exigir("envios_cancelar"))):
    with JOBS_LOCK:
        job = JOBS.get(job_id) or cola.consultar(job_id).get(job_id)
        if job is None:
            raise HTTPException(404, detail="Envío no encontrado")
        if not _puede_controlar_job(sesion, job):
            raise HTTPException(403, detail="No puedes reanudar este envío.")
        if job.get("ambiente") == "desarrollo" and job.get("area_id") is None:
            _exigir_base_desarrollo(sesion, "desarrollo")
        if job.get("estado") in ("completado", "cancelado", "error"):
            return {"ok": False, "estado": job.get("estado"), "detail": "El envío ya finalizó"}
        if job_id not in JOBS:
            cola.controlar(job_id, "activo")
        job["pausado"] = False
        job["estado"] = "en_proceso"
    return {"ok": True, "estado": "en_proceso"}


# ---------------------------------------------------------------------------
# Envíos masivos programados (pestaña Programados en Mensajería).
# El usuario crea solo para su area y requiere aprobación de un superior
# (correo solo a supervisores del area); admin/supervisor crean en cualquier
# area sin confirmación. El scheduler los ejecuta al vencer (solo aprobados).
# ---------------------------------------------------------------------------
ESTADOS_PROG_ACTIVOS = ("pendiente", "aprobado")
ESTADOS_PROG_FINALES = ("rechazado", "cancelado", "enviado", "error")
MAX_PROG_ACTIVOS_POR_CREADOR = 30


class ProgCrearIn(BaseModel):
    incluir_otras_plantillas: bool = False
    area_id: int | None = None
    ambiente: str | None = None  # legacy cuando no hay area
    plantilla_id: int
    programado_para: str  # "YYYY-MM-DDTHH:MM" (hora del servidor)
    limite: int
    centro: str | None = None
    reservo_lista_id: int | None = None
    tratamientos: list[str] = Field(default_factory=list, max_length=50)


# --- Destinatarios preelegidos de cada programado ---------------------------
# Al crear un programado se congela QUIÉN lo va a recibir. Sirve para poder
# programar varios envíos el mismo día (p. ej. medir qué hora rinde más una
# promoción): el sistema reparte la base y cada horario recibe un grupo
# distinto, así que el resultado de cada uno es comparable y nadie recibe la
# promoción dos veces. Los pacientes que se den de baja después se excluyen al
# enviar y se avisa (nunca se escribe a quien pidió la baja).

def _preelegir_pacientes_prog(t: str, amb: str, amb_q: str, n: int, cur=None,
                              reservo_lista_id: int | None = None, emisor: dict | None = None,
                              tratamientos=(), *, clave_unica=None) -> list[dict]:
    """Primeros N pacientes libres: sin opt-out ni baja y no preelegidos por
    otro programado activo. En desarrollo se permite cualquier estado; en
    producción excluye errores y envíos previos. Orden estable por id.

    Si se pasa `cur` (la misma transacción que va a guardar la lista) la lectura
    se hace con FOR UPDATE: dos programados creados a la vez se serializan y no
    pueden quedarse con los mismos pacientes."""
    if n <= 0:
        return []
    solo_pruebas = entorno_valido(amb) == "desarrollo"
    lista_reservo = t == reservo_pacientes.TABLA_LISTA_RESERVO
    cond = []
    if lista_reservo:
        if reservo_lista_id is None:
            raise ValueError("Falta identificar la lista Reservo del envío programado.")
        cond.extend(("p.lista_id = %(lista_id)s", "p.telefono_valido = 1"))
    if not solo_pruebas and columna_existe(t, "estado", amb_q):
        cond.append("p.estado <> 'error'")
    if not solo_pruebas and emisor:
        cond.append(_condicion_sin_envio_anterior(clave_unica=clave_unica))
    if columna_existe(t, "whatsapp_opt_out", amb_q):
        cond.append("p.whatsapp_opt_out = 0")
    if columna_existe(t, "respuesta", amb_q):
        cond.append("(p.respuesta IS NULL OR p.respuesta <> 'baja')")
    cond.append("NOT " + reservas_programadas.existe_reserva_sql(
        reservas_programadas.telefono_sql("p.telefono")))
    params = {}
    if not solo_pruebas and emisor:
        params.update(_parametros_envio_anterior(emisor, clave_unica))
    _filtrar_tratamientos_reservo(cond, params, tratamientos, tabla=t, ambiente=amb_q)
    where = (" WHERE " + " AND ".join(cond)) if cond else ""
    sql = (f"SELECT p.id, p.nombre, p.apellido, p.telefono FROM {t} p{where}"
           " ORDER BY p.id" + ("" if solo_pruebas else " LIMIT %(n)s")
           + (" FOR UPDATE" if cur else ""))
    if lista_reservo:
        params["lista_id"] = int(reservo_lista_id)
    if not solo_pruebas:
        params["n"] = n
    if cur:
        cur.execute(sql, params)
        filas = cur.fetchall()
    else:
        with conectar(amb) as conn, conn.cursor() as c2:
            c2.execute(sql, params)
            filas = c2.fetchall()
    autorizados = _numeros_prueba_editables("desarrollo") if solo_pruebas else None
    candidatos = [
        {"id": r["id"],
         "nombre": " ".join(x for x in [r.get("nombre"), r.get("apellido")] if x),
         "telefono": (r.get("telefono") or "").strip()}
        for r in filas
        if not solo_pruebas or normalizar_telefono(r.get("telefono") or "") in autorizados
    ]
    return candidatos[:n]


def _prog_destinatarios(prog_id: int) -> list[dict]:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT paciente_id, nombre, telefono FROM programado_destinatarios"
            " WHERE prog_id = %s ORDER BY paciente_id",
            (int(prog_id),),
        )
        return [{"id": r["paciente_id"], "nombre": r.get("nombre") or "",
                 "telefono": r.get("telefono") or ""} for r in cur.fetchall()]


def _liberar_destinatarios_prog(prog_id: int) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM programado_destinatarios WHERE prog_id = %s", (int(prog_id),))
        conn.commit()


def _revivir_destinatarios_prog(tabla: str, amb: str, amb_q: str,
                                 ids: list[int], reservo_lista_id: int | None = None, emisor: dict | None = None,
                                 *, clave_unica=None) -> tuple[list[dict], list[dict]]:
    """Revalida lista congelada: producción excluye errores y envíos previos;
    desarrollo permite cualquier estado. En ambos casos excluye bajas/opt-out."""
    if not ids:
        return [], []
    cols = ["p.id", "p.nombre", "p.apellido", "p.telefono"]
    lista_reservo = tabla == reservo_pacientes.TABLA_LISTA_RESERVO
    if lista_reservo:
        cols.append("p.telefono_valido")
    if columna_existe(tabla, "whatsapp_opt_out", amb_q):
        cols.append("p.whatsapp_opt_out")
    if columna_existe(tabla, "respuesta", amb_q):
        cols.append("p.respuesta")
    cond = ["p.id IN (" + ", ".join(f"%(pid_{i})s" for i in range(len(ids))) + ")"]
    args = {f"pid_{i}": int(pid) for i, pid in enumerate(ids)}
    if lista_reservo:
        if reservo_lista_id is None:
            return [], [{"id": pid, "nombre": "", "motivo": "No se pudo identificar la base Reservo"}
                        for pid in ids]
        cond.append("p.lista_id=%(lista_id)s")
        args["lista_id"] = int(reservo_lista_id)
    if entorno_valido(amb) != "desarrollo":
        if columna_existe(tabla, "estado", amb_q):
            cond.append("p.estado <> 'error'")
        if emisor:
            args.update(_parametros_envio_anterior(emisor, clave_unica))
            cond.append(_condicion_sin_envio_anterior(clave_unica=clave_unica))
    with conectar(amb) as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(cols)} FROM {tabla} p WHERE " + " AND ".join(cond),
            args,
        )
        filas = cur.fetchall()
    por_id = {r["id"]: r for r in filas}
    vivos, excluidos = [], []
    for pid in ids:
        r = por_id.get(pid)
        if r is None:
            excluidos.append({"id": pid, "nombre": "", "motivo": "No disponible: error, envío anterior o registro eliminado"})
        elif r.get("whatsapp_opt_out") or (r.get("respuesta") or "") == "baja":
            excluidos.append({"id": pid, "nombre": " ".join(
                x for x in [r.get("nombre"), r.get("apellido")] if x),
                "motivo": "Se dio de baja antes del envío"})
        elif lista_reservo and not r.get("telefono_valido"):
            excluidos.append({"id": pid, "nombre": " ".join(
                x for x in [r.get("nombre"), r.get("apellido")] if x),
                "motivo": "Teléfono no válido"})
        else:
            vivos.append({"id": pid, "nombre": " ".join(
                x for x in [r.get("nombre"), r.get("apellido")] if x),
                "telefono": (r.get("telefono") or "").strip()})
    return vivos, excluidos


def _validar_plantilla_programable(plantilla: dict | None, area_id: int | None,
                                   *, lista_reservo: bool = False) -> dict:
    """La plantilla debe existir, no ser especial, estar aprobada por Meta y
    con revisión interna aprobada; si es de un area, solo sirve en esa area."""
    if plantilla is None:
        raise HTTPException(404, detail="Plantilla no encontrada")
    if {"nombre_paciente", "nombre_doc"}.intersection(
            variables_del_cuerpo(plantilla.get("texto") or "")):
        raise HTTPException(400, detail="Esta plantilla usa datos del CSV de reagendamiento; "
                            "asígnala en Configuración → Citas atendidas.")
    if plantilla.get("especial"):
        raise HTTPException(400, detail="El mensaje de call center no se puede programar: se manda solo.")
    if plantilla.get("whatsapp_template_status") != "APPROVED":
        raise HTTPException(
            400,
            detail=_mensaje_estado_meta_no_enviable(
                plantilla.get("whatsapp_template_status"), "programar envíos",
            ),
        )
    if _aprobacion_plantilla(plantilla) == "pendiente":
        raise HTTPException(400, detail="Esta plantilla está pendiente de aprobación interna.")
    if _aprobacion_plantilla(plantilla) == "rechazada":
        raise HTTPException(400, detail="Esta plantilla fue rechazada en la revisión interna.")
    tpl_esp = plantilla.get("area_id")
    if tpl_esp is not None and not lista_reservo and area_id != tpl_esp:
        raise HTTPException(400, detail="Esta plantilla pertenece a otra área.")
    if area_id is not None:
        _exigir_emisor_de_plantilla(plantilla, plantilla.get('centro_codigo'), area_id)
    return plantilla


def _prog_es_base_desarrollo(f: dict) -> bool:
    return f.get("ambiente") == "desarrollo" and f.get("area_id") is None


def _puede_cancelar_programado(f: dict, sesion: dict) -> bool:
    # Pendiente solo se acepta o rechaza; cancelar aplica una vez aprobado.
    if f["estado"] != "aprobado" or not tiene_permiso(sesion, "envios_cancelar"):
        return False
    return _es_privilegiado(sesion) or (
        f.get("area_id") in (sesion.get("area_ids") or []) and
        (sesion.get("rol") == "supervisor" or (sesion.get("usuario") or "").strip().lower()
         == (f.get("creador") or "").strip().lower())
    )


def _prog_a_respuesta(f: dict, sesion: dict, preelegidos: int | None = None, *, centros=None, costos=None) -> dict:
    nombre_area = f.get("area_nombre") or ""
    if "area_nombre" not in f and f.get("area_id") is not None:
        esp = servicio_areas.obtener_area(f["area_id"])
        nombre_area = (esp or {}).get("nombre_visible") or ""
    if centros is None:
        centros = catalogo_centros(incluir_inactivas=True)
    priv = _es_privilegiado(sesion)
    es_sup = sesion.get("rol") == "supervisor"
    puede_decidir = f["estado"] == "pendiente" and (
        priv or (tiene_permiso(sesion, "envios_decidir") and f.get("area_id") is not None
                 and f["area_id"] in (sesion.get("area_ids") or [])))
    # Costo aproximado solo para admin/dev/supervisor y mientras el envío
    # todavía no se ejecutó. Se cobra cuando el envío se realice.
    puede_ver_costo = priv or es_sup
    puede_ver_preelegidos = _prog_es_base_desarrollo(f)
    costo = None
    if puede_ver_costo and f["estado"] in ("pendiente", "aprobado", "enviando"):
        costo = _prog_costo_estimado(f, plantilla_nombre=f.get("plantilla_nombre") or "",
                                     elegibles=preelegidos, costos=costos)
    return {
        "id": f["id"], "area_id": f.get("area_id"),
        "reservo_lista_id": f.get("reservo_lista_id"),
        "base_nombre": f.get("reservo_base_nombre") or f.get("tabla") or "",
        "centro_codigo": f.get("centro_codigo"),
        "centro": centros.get(f.get("centro_codigo"), "Emisor histórico no identificado"),
        "numero_emisor": f.get("numero_emisor"),
        "area": nombre_area,
        "tabla": f.get("reservo_base_nombre") or f.get("tabla") or "",
        "ambiente": f.get("ambiente") or "produccion",
        "plantilla_id": f.get("plantilla_id"), "plantilla": f.get("plantilla_nombre") or "",
        "limite": f.get("limite"), "preelegidos": preelegidos,
        "incluir_otras_plantillas": bool(f.get("incluir_otras_plantillas")),
        "programado_para": f["programado_para"].strftime("%d-%m-%Y %H:%M") if f.get("programado_para") else "",
        "estado": f.get("estado"), "creador": f.get("creador") or "",
        "creador_nombre": f.get("creador_nombre") or "",
        "creado": f["creado"].strftime("%d-%m-%Y %H:%M") if f.get("creado") else "",
        "decidido_por": f.get("decidido_por") or "", "motivo": f.get("motivo") or "",
        "job_id": f.get("job_id") or "",
         "puede_decidir": puede_decidir, "puede_cancelar": _puede_cancelar_programado(f, sesion),
         "puede_ver_preelegidos": puede_ver_preelegidos,
         "puede_ver_costo": puede_ver_costo, "costo": costo,
    }


def _prog_costo_estimado(f: dict, plantilla_nombre: str = "",
                         elegibles: int | None = None, *, costos=None) -> dict | None:
    """Costo aproximado: destinatarios preelegidos o, si no se conocen,
    elegibles de la tabla. En desarrollo se incluyen todos los estados; en
    producción solo pendientes. Ninguno incluye opt-out ni bajas."""
    try:
        amb = f.get("ambiente") or "produccion"
        tabla = f.get("tabla") or nombre_base(amb)
        if not tabla:
            return None
        if elegibles is None:
            amb_q = "produccion" if f.get("area_id") is not None else amb
            _, elegibles, reservados = _contar_elegibles_tabla(
                tabla, amb_q, amb, f.get("reservo_lista_id"))
            elegibles -= reservados
            # Programados antiguos sin lista preelegida: no estimar el costo
            # sobre toda la base cuando se configuró una cantidad menor.
            if f.get("limite") is not None:
                elegibles = min(elegibles, max(0, int(f["limite"])))
        if costos is None:
            plantillas = leer_plantillas()
            tarifas = _tarifas_para_estimacion(plantillas)
            plantilla = next((p for p in plantillas if p.get("id") == f.get("plantilla_id")), None)
        else:
            plantillas_por_id, tarifas = costos
            plantilla = plantillas_por_id.get(f.get("plantilla_id"))
        if plantilla is None:
            return None
        costo = _costo_estimado_por_clave(plantilla.get("clave", ""), elegibles, tarifas=tarifas)
        if not costo:
            return None
        costo["elegibles"] = elegibles
        costo["aviso_de_cobro"] = True
        return costo
    except Exception as e:
        log_error(f"costo programado {f.get('id')}", e)
        return None


def _exigir_prog_decisor(sesion: dict, f: dict) -> None:
    """Quién puede decidir: admin/dev o permiso explícito en su área."""
    if _es_privilegiado(sesion):
        return
    if tiene_permiso(sesion, "envios_decidir") and f.get("area_id") is not None \
            and f["area_id"] in (sesion.get("area_ids") or []):
        return
    raise HTTPException(403, detail="No tienes permiso para aprobar o rechazar este envío.")


def _correos_supervisores_decisores(area_id: int, *, excluir: str | None = None) -> list[str]:
    """Solo envía enlaces de decisión a supervisores aún autorizados."""
    correos = []
    for supervisor in servicio_areas.correos_supervisores_area(area_id):
        if excluir and (supervisor.get("usuario") or "").strip().lower() == excluir.strip().lower():
            continue
        usuario = usuario_buscar(supervisor.get("usuario") or "")
        if usuario and usuario.get("activo", True) and "envios_decidir" in permisos_efectivos(usuario):
            correo = supervisor.get("correo")
            if correo and correo not in correos:
                correos.append(correo)
    return correos


def crear_programado(body: ProgCrearIn, sesion: dict = Depends(exigir("mensajeria"))):
    if not tiene_permiso(sesion, "envio_programado"):
        raise HTTPException(403, detail="No tienes permiso para crear envíos programados.")
    emisor = _exigir_centro_envio(body.centro)
    try:
        cuando = datetime.datetime.strptime((body.programado_para or "").strip(), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise HTTPException(422, detail="Fecha/hora inválida (usa el selector).")
    if cuando <= datetime.datetime.now() + datetime.timedelta(seconds=60):
        raise HTTPException(422, detail="Programa con al menos 1 minuto de anticipación.")
    limite = body.limite
    if limite < 1:
        raise HTTPException(422, detail="La cantidad debe ser de 1 paciente o más.")

    lista_id = int(body.reservo_lista_id) if body.reservo_lista_id is not None else None
    lista_reservo = None
    esp = None
    if lista_id is not None:
        if not _es_privilegiado(sesion):
            raise HTTPException(403, detail="Las bases de Reservo son exclusivas de administradores y desarrolladores.")
        if body.area_id is not None:
            raise HTTPException(422, detail="No se puede combinar una base de Reservo con un área.")
        amb, tabla = "produccion", reservo_pacientes.TABLA_LISTA_RESERVO
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT id,nombre,clinica_codigo FROM reservo_bases_contacto WHERE id=%s",
                        (lista_id,))
            lista_reservo = cur.fetchone()
        if not lista_reservo:
            raise HTTPException(404, detail="La base de Reservo no existe.")
        if not mismo_centro(emisor["codigo"], lista_reservo["clinica_codigo"]):
            raise HTTPException(422, detail="La lista solo puede enviarse desde el número de su clínica.")
    elif body.area_id is not None:
        esp = _exigir_area(sesion, body.area_id)  # 404/403 (usuario: solo sus areas)
        amb, tabla = "produccion", esp["nombre_tabla_base"]
    else:
        try:
            amb = entorno_valido(body.ambiente or "produccion")
        except ValueError:
            raise HTTPException(400, detail=f"Entorno inválido: '{body.ambiente}'")
        if sesion.get("rol") == "usuario" and amb != "desarrollo":
            raise HTTPException(403, detail="Solo puedes programar para tu área o la base de desarrollo.")
        tabla = nombre_base(amb)

    if config_get("entorno", "desarrollo").strip().lower() == "desarrollo" \
            and (amb != "desarrollo" or esp is not None):
        raise HTTPException(
            403,
            detail=("El sistema está en Desarrollo: solo puedes programar envíos "
                    "para pacientes_dev y números de prueba."),
        )
    _exigir_base_desarrollo(sesion, amb, body.area_id)

    # Tope real: elegibles libres (en desarrollo incluye todos los estados),
    # sin repetir destinatarios ya reservados ni superar el cupo de Meta.
    amb_q = "produccion" if esp is not None else amb
    plantilla = _validar_plantilla_programable(
        next((p for p in leer_plantillas() if p["id"] == body.plantilla_id), None),
        esp["id"] if esp else None, lista_reservo=bool(lista_reservo))
    _exigir_emisor_de_plantilla(plantilla, emisor["codigo"], body.area_id)
    clave_unica = _clave_unica_envio(body, plantilla, amb)
    _, elegibles, reservados = _contar_elegibles_tabla(
        tabla, amb_q, amb, lista_id, emisor, body.tratamientos, clave_unica=clave_unica)
    libres = max(0, elegibles - reservados)
    etiqueta_elegibles = ("pacientes de prueba elegibles" if amb == "desarrollo"
                          else "pacientes elegibles")
    info_limite = None
    if amb == "produccion" and config_get("metodo_envio", "").strip() == "api_oficial":
        info_limite = _limite_mensajeria_fecha(cuando.date(), emisor["phoneNumberId"])
    if info_limite and info_limite["disponibles"] <= 0:
        raise HTTPException(429, detail=(
            f"Límite diario de WhatsApp alcanzado para {cuando:%d/%m/%Y}: "
            f"{info_limite['enviados_dia']} usuarios ya contactados y "
            f"{info_limite['reservados_dia']} reservados por otros programados "
            f"(límite {info_limite['tier']}). Elige otra fecha o sube el límite en Configuración."))
    tope = min(libres, info_limite["disponibles"]) if info_limite else libres
    if limite is not None and limite > tope:
        if libres <= 0:
            if elegibles <= 0:
                mensaje = ("No hay pacientes de prueba elegibles en esta base para programar."
                           if amb == "desarrollo"
                           else "No hay pacientes elegibles en esta base. Revisa los envíos previos, las bajas y los errores.")
                raise HTTPException(422, detail=mensaje)
            raise HTTPException(422, detail=(
                f"No quedan pacientes libres: los {elegibles} {etiqueta_elegibles} de esta base "
                f"ya están preelegidos por otros envíos programados activos. Cancela alguno o espera a que "
                f"se complete."))
        if info_limite:
            raise HTTPException(422, detail=(
                f"El límite no puede superar los {libres} {etiqueta_elegibles} libres de la base de datos "
                f"ni los {info_limite['disponibles']} que quedan del límite diario de Meta para "
                f"{cuando:%d/%m/%Y} ({info_limite['tier']} usuarios; "
                f"{info_limite['enviados_dia']} enviados y {info_limite['reservados_dia']} "
                f"reservados por otros programados). Usa {tope} o menos, o déjalo vacío para enviar a "
                f"todos los disponibles."))
        raise HTTPException(422, detail=(
            f"El límite no puede superar los {libres} {etiqueta_elegibles} libres de la base de "
            f"datos. Usa {tope} o menos, o déjalo vacío para enviar a todos."))

    if lista_reservo and not mismo_centro(plantilla.get("centro_codigo"), lista_reservo["clinica_codigo"]):
        raise HTTPException(422, detail="La clínica de la plantilla y la lista Reservo no coincide.")
    # La muestra de Meta (hello_world) solo se puede probar en desarrollo.
    if _es_plantilla_protegida(plantilla) and (esp is not None or amb != "desarrollo"):
        raise HTTPException(
            400,
            detail="La plantilla Hello World es solo una muestra: únicamente se puede programar para la base de desarrollo.",
        )

    creador = (sesion.get("usuario") or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM envios_programados"
            " WHERE creador = %s AND estado IN ('pendiente', 'aprobado')",
            (creador,),
        )
        if int((cur.fetchone() or {}).get("n") or 0) >= MAX_PROG_ACTIVOS_POR_CREADOR:
            raise HTTPException(429, detail="Tienes demasiados envíos programados pendientes: cancela alguno.")

    # El permiso de creación directa decide si necesita aprobación de un
    # superior. Admin/dev siempre tienen ese permiso implícito.
    directo = not _envio_requiere_confirmacion(sesion, "programado", amb)
    estado = "aprobado" if directo else "pendiente"
    token = None if directo else uuid.uuid4().hex

    # El sistema preelige QUIÉN recibe este envío y lo congela: así varios
    # envíos del mismo día reparten la base sin repetir pacientes y el resultado
    # de cada horario es comparable. La lectura y el guardado van en la misma
    # transacción (con FOR UPDATE) para que dos creations simultáneas no se
    # repartan los mismos pacientes.
    n_preelegir = limite if limite is not None else tope
    if n_preelegir <= 0:
        raise HTTPException(422, detail=(
            f"No quedan pacientes libres en esta base: los {elegibles} {etiqueta_elegibles} ya están "
            f"preelegidos por otros envíos programados activos. Cancela alguno o espera a que "
            f"se complete."))

    with conectar() as conn, conn.cursor() as cur:
        with reservas_programadas.bloqueo_creacion(cur) as tomado:
            if not tomado:
                raise HTTPException(409, detail="Hay otro envío reservando pacientes. Inténtalo de nuevo.")
            preelegidos = _preelegir_pacientes_prog(
                tabla, amb, amb_q, n_preelegir, cur=cur, reservo_lista_id=lista_id,
                emisor=emisor, tratamientos=body.tratamientos, clave_unica=clave_unica)
            if len(preelegidos) != n_preelegir:
                conn.rollback()
                raise HTTPException(422, detail=(
                    "La disponibilidad de la base cambió. Actualiza el cupo y elige una nueva cantidad."))
            cur.execute(
                "INSERT INTO envios_programados (area_id, reservo_lista_id, tabla, ambiente, plantilla_id, plantilla_nombre,"
                " limite, programado_para, estado, creador, creador_nombre, decidido_por, token,"
                " centro_codigo, wa_phone_id, numero_emisor, incluir_otras_plantillas)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (esp["id"] if esp else None, lista_id, tabla, amb, plantilla["id"], plantilla.get("nombre") or "",
                 limite, cuando.strftime("%Y-%m-%d %H:%M"), estado, creador,
                 (sesion.get("nombre") or "Usuario"), (creador if directo else ""), token,
                 emisor["codigo"], emisor["phoneNumberId"], emisor["phoneNumber"], body.incluir_otras_plantillas),
            )
            prog_id = cur.lastrowid
            cur.executemany(
                "INSERT INTO programado_destinatarios (prog_id, paciente_id, nombre, telefono)"
                " VALUES (%s, %s, %s, %s)",
                [(prog_id, p["id"], p["nombre"][:150],
                  (normalizar_telefono(p["telefono"]) or p["telefono"])[:32])
                 for p in preelegidos],
            )
            conn.commit()

    if not directo:
        if not esp:
            _liberar_destinatarios_prog(prog_id)
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM envios_programados WHERE id = %s", (prog_id,))
                conn.commit()
            raise HTTPException(409, detail="Sin área no hay supervisores a quienes pedir confirmación.")
        sups = _correos_supervisores_decisores(esp["id"])
        if not sups:
            _liberar_destinatarios_prog(prog_id)
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("DELETE FROM envios_programados WHERE id = %s", (prog_id,))
                conn.commit()
            raise HTTPException(409, detail="El área no tiene supervisores con permiso de aprobación y correo configurado.")
        # Mismo correo que el envío manual, con los destinatarios preelegidos.
        _enviar_correo_prog(sups, prog_id, plantilla.get("nombre") or "", esp["nombre_visible"],
                            cuando.strftime("%d-%m-%Y %H:%M"), limite,
                            (sesion.get("nombre") or creador), token,
                            plantilla_texto=plantilla.get("texto") or "",
                            tabla_nombre=amb,
                            plantilla_clave=plantilla.get("clave") or "",
                            incluir_otras_plantillas=body.incluir_otras_plantillas,
                            total=len(preelegidos),
                            cupo_meta=info_limite)
    return {"ok": True, "id": prog_id, "estado": estado, "preelegidos": len(preelegidos)}


def _enviar_correo_prog(destinatarios: list, prog_id: int, plantilla_nombre: str,
                        area_nombre: str, cuando_txt: str, limite: int | None,
                        solicitante: str, token: str, plantilla_texto: str = "",
                        tabla_nombre: str = "", plantilla_clave: str = "",
                        total: int | None = None, cupo_meta: dict | None = None,
                        incluir_otras_plantillas: bool = False) -> bool:
    """Aviso a supervisores del area: confirman/rechazan con enlaces por token.
    Mismo cuerpo que el correo del envío manual; lo único que cambia es la línea
    «Tipo de envío», que dice Programado y la fecha programada."""
    c = _config_correo()
    emisor = c["emisor"]
    base = url_base()
    if not emisor:
        print(f"[CORREO-PROG] Emisor no configurado. Programado {prog_id}")
        return False
    host, pwd = c["host"], c["pwd"]
    total = int(total or limite or 0)
    costo = _costo_estimado_por_clave(plantilla_clave, total) if total else None
    costo_txt = _fmt_moneda(costo["costo"], costo["moneda"]) if costo else "no disponible"
    _, cupo_asunto = _resumen_cupo_meta_html(cupo_meta, total)
    if not host or not pwd:
        print(f"[CORREO-PROG SIMULADO] Para {', '.join(destinatarios)}: {solicitante} programó"
              f" '{plantilla_nombre}' ({area_nombre}) para {cuando_txt} -"
              f" confirmar {base}/api/notificaciones/programados/aprobar/{token} |"
              f" rechazar {base}/api/notificaciones/programados/rechazar/{token}"
              f" - {total} personas, costo aprox. {costo_txt}, Meta: {cupo_asunto}")
        return True
    limite_txt = f" (límite {limite} mensajes)" if limite else ""
    subject = (f"[SNW] {solicitante} pide confirmar un envío programado - "
               f"{total} destinatarios (~{costo_txt}) | Meta: {cupo_asunto}")
    base_nombre = f"{tabla_nombre} ({area_nombre})" if (tabla_nombre and area_nombre) \
        else (tabla_nombre or area_nombre)
    html = _html_correo_envio(
        solicitante=solicitante,
        tipo="Programado",
        tipo_detalle=(f" para el <strong>{_html.escape(cuando_txt)}</strong>{limite_txt}."
                      + (" Incluye pacientes que recibieron otras plantillas." if incluir_otras_plantillas else "")
                      + " Si no se confirma antes de la fecha, el envío no se ejecuta."),
        base_nombre=base_nombre,
        total=total,
        plantilla_nombre=plantilla_nombre,
        plantilla_texto=plantilla_texto,
        costo=costo,
        url_confirmar=f"{base}/api/notificaciones/programados/aprobar/{token}",
        url_rechazar=f"{base}/api/notificaciones/programados/rechazar/{token}",
        token=token,
        cupo_meta=cupo_meta,
    )
    ok = _enviar_correo_html(destinatarios, subject, html)
    if not ok:
        log_error(f"_enviar_correo_prog {prog_id}", RuntimeError("fallo el envio por SMTP"))
    return ok


def _prog_visible(sesion: dict, f: dict) -> bool:
    """Visibilidad de un programado: admin/dev/supervisor todo; usuario solo
    los suyos y los de su area."""
    if _prog_es_base_desarrollo(f) and not _es_privilegiado(sesion):
        return False
    if _es_privilegiado(sesion) or sesion.get("rol") == "supervisor":
        return True
    yo = (sesion.get("usuario") or "").strip().lower()
    mias = set(sesion.get("area_ids") or [])
    return (f.get("creador") or "").strip().lower() == yo \
        or (f.get("area_id") is not None and f["area_id"] in mias)


def listar_programados(sesion: dict = Depends(exigir("mensajeria"))):
    # Lo más reciente primero (por creación, no por fecha programada: si no, un
    # envío lejano en el futuro tapa los nuevos).
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT p.*,b.nombre AS reservo_base_nombre,a.nombre_visible AS area_nombre FROM envios_programados p"
            " LEFT JOIN reservo_bases_contacto b ON b.id=p.reservo_lista_id"
            " LEFT JOIN areas a ON a.id=p.area_id"
            " ORDER BY p.creado DESC,p.id DESC LIMIT 200"
        )
        filas = cur.fetchall()
    # Admin/dev lo ven todo; el supervisor también (decide en sus areas,
    # pero ve el panorama completo como en el resto del sistema).
    visibles = [f for f in filas if _prog_visible(sesion, f)]
    # Cuántos pacientes quedaron preelegidos en cada uno (una sola consulta).
    conteo = _conteo_preelegidos([f["id"] for f in visibles])
    centros = catalogo_centros(incluir_inactivas=True) if visibles else {}
    costos = None
    if (_es_privilegiado(sesion) or sesion.get("rol") == "supervisor") and any(
            f["estado"] in ("pendiente", "aprobado", "enviando") for f in visibles):
        try:
            plantillas = leer_plantillas()
            costos = ({p["id"]: p for p in plantillas}, _tarifas_para_estimacion(plantillas))
        except Exception as exc:
            log_error("costos de la lista de programados", exc)
            costos = ({}, None)
    return [_prog_a_respuesta(f, sesion, preelegidos=conteo.get(f["id"], 0),
                              centros=centros, costos=costos) for f in visibles]


def _conteo_preelegidos(prog_ids: list[int]) -> dict[int, int]:
    if not prog_ids:
        return {}
    ph = ", ".join("%s" for _ in prog_ids)
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT prog_id, COUNT(*) AS n FROM programado_destinatarios"
            f" WHERE prog_id IN ({ph}) GROUP BY prog_id",
            tuple(prog_ids),
        )
        return {r["prog_id"]: int(r["n"] or 0) for r in cur.fetchall()}


def destinatarios_programado(prog_id: int, sesion: dict = Depends(exigir("mensajeria"))):
    """Lista congelada de pacientes de un programado: la que el sistema preeligió
    al crearlo. Solo se muestra para envíos a la base de desarrollo."""
    f = _traer_programado(prog_id)
    if not _prog_visible(sesion, f):
        raise HTTPException(404, detail="Envío programado no encontrado.")
    if not _prog_es_base_desarrollo(f):
        raise HTTPException(403, detail="Los preelegidos solo se pueden ver en la base de desarrollo.")
    destinatarios = _prog_destinatarios(prog_id)
    puede_ver_datos = tiene_permiso(sesion, "pacientes_ver_datos")
    for d in destinatarios:
        if not puede_ver_datos:
            d["nombre"] = _iniciales_paciente(d.get("nombre"))
            d["telefono"] = _telefono_paciente_oculto(d.get("telefono"))
    return {"id": f["id"], "total": len(destinatarios), "destinatarios": destinatarios}


def resumen_programados(sesion: dict = Depends(exigir("mensajeria"))):
    """Foto ligera de la lista de programados (solo id y estado de lo visible)
    para que la pantalla detecte en segundos un alta o una decisión - propia, de
    otro supervisor o hecha desde el correo - sin recargar la lista entera.
    Mismo orden que `listar_programados` para que las firmas coincidan."""
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, estado, creador, area_id, ambiente FROM envios_programados"
            " ORDER BY creado DESC, id DESC LIMIT 200"
        )
        filas = cur.fetchall()
    visibles = [f for f in filas if _prog_visible(sesion, f)]
    return {
        "items": [[f["id"], f["estado"]] for f in visibles],
        "pendientes": sum(1 for f in visibles if f["estado"] == "pendiente"),
    }


def _traer_programado(prog_id: int) -> dict:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT p.*,b.nombre AS reservo_base_nombre FROM envios_programados p"
                    " LEFT JOIN reservo_bases_contacto b ON b.id=p.reservo_lista_id"
                    " WHERE p.id = %s", (int(prog_id),))
        f = cur.fetchone()
    if not f:
        raise HTTPException(404, detail="Envío programado no encontrado.")
    return f


def aprobar_programado(prog_id: int, sesion: dict = Depends(exigir("envios_decidir"))):
    f = _traer_programado(prog_id)
    if _prog_es_base_desarrollo(f):
        _exigir_base_desarrollo(sesion, "desarrollo")
    _exigir_prog_decisor(sesion, f)
    if f["estado"] == "aprobado":
        return _prog_a_respuesta(f, sesion)  # idempotente (doble click)
    if f["estado"] != "pendiente":
        raise HTTPException(409, detail=f"Ya está {f['estado']}: no se puede aprobar.")
    quien = (sesion.get("usuario") or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE envios_programados SET estado = 'aprobado', decidido_por = %s, token = NULL"
            " WHERE id = %s AND estado = 'pendiente'",
            (quien, f["id"]),
        )
        conn.commit()
    return _prog_a_respuesta(_traer_programado(f["id"]), sesion)


def rechazar_programado(prog_id: int, body: dict | None = None, sesion: dict = Depends(exigir("envios_decidir"))):
    f = _traer_programado(prog_id)
    if _prog_es_base_desarrollo(f):
        _exigir_base_desarrollo(sesion, "desarrollo")
    if f["estado"] != "pendiente":
        raise HTTPException(409, detail=f"Ya está {f['estado']}: no se puede rechazar.")
    _exigir_prog_decisor(sesion, f)
    motivo = str((body or {}).get("motivo") or "").strip()[:255]
    quien = (sesion.get("usuario") or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE envios_programados SET estado = 'rechazado', decidido_por = %s, motivo = %s, token = NULL"
            " WHERE id = %s AND estado = 'pendiente'",
            (quien, motivo, f["id"]),
        )
        conn.commit()
    return _prog_a_respuesta(_traer_programado(f["id"]), sesion)


def cancelar_programado(prog_id: int, sesion: dict = Depends(exigir("envios_cancelar"))):
    # Solo se cancela una vez aprobado: lo pendiente solo se acepta o rechaza.
    f = _traer_programado(prog_id)
    if _prog_es_base_desarrollo(f):
        _exigir_base_desarrollo(sesion, "desarrollo")
    if f["estado"] != "aprobado":
        raise HTTPException(409, detail=f"Ya está {f['estado']}: no se puede cancelar.")
    if not _es_privilegiado(sesion):
        if f.get("area_id") not in (sesion.get("area_ids") or []):
            raise HTTPException(403, detail="No tienes acceso a esta área.")
        if sesion.get("rol") == "supervisor":
            pass  # superiores cancelan cualquiera
        elif (sesion.get("usuario") or "").strip().lower() != (f.get("creador") or "").strip().lower():
            raise HTTPException(403, detail="Solo puedes cancelar los que creaste tú.")
    quien = (sesion.get("usuario") or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE envios_programados SET estado = 'cancelado', decidido_por = %s, token = NULL"
            " WHERE id = %s AND estado = 'aprobado'",
            (quien, f["id"]),
        )
        conn.commit()
    return _prog_a_respuesta(_traer_programado(f["id"]), sesion)


def _traer_programado_token(token: str) -> dict:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM envios_programados WHERE token = %s", ((token or "").strip(),))
        f = cur.fetchone()
    if not f:
        return {}
    return f


def aprobar_programado_token(token: str):
    """Enlace del correo a supervisores: aprueba sin sesión (igual que la
    confirmación de envíos inmediatos). De un solo uso."""
    f = _traer_programado_token(token)
    if not f:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    if f["estado"] == "aprobado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue aprobado</h2></body></html>")
    if f["estado"] != "pendiente":
        return HTMLResponse(f"<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Ya está {f['estado']}: no se puede aprobar</h2></body></html>")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE envios_programados SET estado = 'aprobado', decidido_por = 'correo', token = NULL"
            " WHERE id = %s AND estado = 'pendiente'",
            (f["id"],),
        )
        conn.commit()
    return HTMLResponse(f"""
<html><head><meta charset='utf-8'><title>Envío aprobado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1);'>
<h2 style='color:#128c7e; margin-top:0;'>&#10003; Envío programado aprobado</h2>
<p>Se ejecutará en la fecha programada.</p>
<p style='color:#66757f; font-size:14px;'>Puedes cerrar esta ventana.</p>
</div>
</body></html>
""")


def form_rechazo_programado(token: str):
    f = _traer_programado_token(token)
    if not f:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    if f["estado"] == "rechazado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue rechazado</h2></body></html>")
    if f["estado"] != "pendiente":
        return HTMLResponse(f"<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Ya está {f['estado']}</h2></body></html>")
    plantilla = _html.escape(f.get("plantilla_nombre") or "")
    return HTMLResponse(f"""
<html><head><meta charset='utf-8'><title>Rechazar envío programado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1); text-align:left;'>
<h2 style='color:#b23b37; margin-top:0;'>Rechazar envío programado</h2>
<p>Vas a rechazar la plantilla <strong>{plantilla}</strong>.</p>
<form method="POST" action="/api/notificaciones/programados/rechazar/{token}">
  <label style="display:block; font-size:14px; color:#66757f; margin:14px 0 6px;">Motivo para el solicitante (opcional, máximo 255 caracteres):</label>
  <textarea name="motivo" rows="4" maxlength="255" style="width:100%; padding:10px; font:inherit; font-size:14px; border:1px solid #dde1e6; border-radius:8px;"></textarea>
  <div style="margin-top:20px; text-align:right;">
    <button type="submit" style="background:#b23b37; color:#fff; border:none; padding:11px 22px; border-radius:10px; font-weight:700; cursor:pointer; font-family:inherit;">Rechazar</button>
  </div>
</form>
</div>
</body></html>
""")


def rechazar_programado_token(token: str, motivo: str = Form("")):
    f = _traer_programado_token(token)
    if not f:
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h3>Solicitud no encontrada o expirada</h3></body></html>", status_code=404)
    if f["estado"] == "rechazado":
        return HTMLResponse("<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Este envío ya fue rechazado</h2></body></html>")
    if f["estado"] != "pendiente":
        return HTMLResponse(f"<html><body style='font-family:Arial; text-align:center; padding:40px;'><h2>Ya está {f['estado']}</h2></body></html>")
    motivo = (motivo or "").strip()[:255]
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE envios_programados SET estado = 'rechazado', decidido_por = 'correo', motivo = %s, token = NULL"
            " WHERE id = %s AND estado = 'pendiente'",
            (motivo, f["id"]),
        )
        conn.commit()
    return HTMLResponse("""
<html><head><meta charset='utf-8'><title>Envío rechazado</title></head>
<body style='font-family: Segoe UI, Arial; text-align:center; padding:40px; background:#f0f2f5;'>
<div style='background:#fff; max-width:520px; margin:40px auto; padding:32px; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.1);'>
<h2 style='color:#b23b37; margin-top:0;'>Envío programado rechazado</h2>
<p>No se ejecutará. Puedes cerrar esta ventana.</p>
</div>
</body></html>
""")


# ---------------------------------------------------------------------------
# Scheduler: ejecuta los programados vencidos (solo aprobados). Corre en el
# mismo proceso (un solo worker) cada 30 s; reclama cada fila con un UPDATE
# atómico para no ejecutarla dos veces.
# ---------------------------------------------------------------------------
def _marcar_prog(fila_id: int, estado: str, motivo: str = "", job_id: str | None = None) -> None:
    with conectar() as conn, conn.cursor() as cur:
        if job_id:
            cur.execute(
                "UPDATE envios_programados SET estado = %s, motivo = %s, job_id = %s WHERE id = %s",
                (estado, (motivo or "")[:255], job_id, int(fila_id)),
            )
        else:
            cur.execute(
                "UPDATE envios_programados SET estado = %s, motivo = %s WHERE id = %s",
                (estado, (motivo or "")[:255], int(fila_id)),
            )
        conn.commit()


def _motivo_cupo_meta(f: dict, info: dict) -> str:
    """Motivo para cuando no queda cupo de Meta el día del envío."""
    return (f"No se envió: el límite diario de Meta está agotado para ese día. "
            f"Disponibles {info['disponibles']} de {info['tier']} usuarios únicos en 24 h "
            f"(ya se contactó a {info['usados_24h']}). Reprograma para otro día o sube el "
            f"límite en Configuración.")


def _avisar_creador_prog(f: dict, motivo: str, titulo: str = "", asunto: str = "") -> None:
    """Avisa a quien creó el programado (admin o usuario) que su envío no salió
    como estaba previsto: falta de cupo de Meta, lista vacía o pacientes dados de
    baja. Si no tiene correo configurado, el motivo queda igual a la vista en la
    lista de programados."""
    creador = (f.get("creador") or "").strip().lower()
    prog_id = f.get("id")
    if not creador:
        return
    titulo = titulo or "Tu envío programado no se realizó"
    if not asunto:
        asunto = f"[SNW] Envío programado de {creador} no se realizó (cupo de WhatsApp)"
    try:
        cuenta = usuario_buscar(creador) or {}
    except Exception as e:
        log_error(f"usuario_buscar (aviso programado {prog_id})", e)
        cuenta = {}
    correo = (cuenta.get("correo_recuperacion") or "").strip()
    base = url_base()
    c = _config_correo()
    emisor = c["emisor"]
    # Sin correo propio (cuentas antiguas sin correo de recuperación) el aviso
    # va al destino global de la aplicación, para que alguien lo reciba.
    correo = correo or (c.get("destino") or "").strip()
    if not correo:
        print(f"[PROG] Programado {prog_id}: sin correo configurado para {creador} -> {motivo}")
        return
    propio = correo == (cuenta.get("correo_recuperacion") or "").strip()
    if not emisor or not c["host"] or not c["pwd"]:
        print(f"[CORREO SIMULADO] Aviso de cupo para {correo}: {motivo}")
        return
    html = f"""
    <html><body style="font-family: Arial, sans-serif; color: #24303c;">
      <h2>{_html.escape(titulo)}</h2>
      <p>Hola <strong>{_html.escape(cuenta.get('nombre') or creador)}</strong>,</p>
      <p>Sobre el envío programado de la plantilla
      <strong>{_html.escape(f.get('plantilla_nombre') or '')}</strong> para el
      <strong>{f['programado_para'].strftime('%d-%m-%Y %H:%M') if f.get('programado_para') else ''}</strong>:</p>
      <p style="background:#f5f7f8; border-left:4px solid #b23b37; padding:12px 14px; border-radius:6px;">
        {_html.escape(motivo)}</p>
      <p><a href="{base}" style="display:inline-block; background:#128c7e; color:#fff; padding:12px 22px; border-radius:8px; text-decoration:none; font-weight:bold;">Ver envíos programados</a></p>
    </body></html>
    """
    ok = _enviar_correo_html([correo], asunto, html)
    print(f"[PROG] Programado {prog_id}: aviso al creador enviado a {correo} "
          f"({'creador' if propio else 'destino global'}; ok={ok})")


def _ejecutar_programado(f: dict) -> None:
    """Lanza un programado vencido reutilizando el pipeline normal (misma
    elegibilidad, límites y registro). La sesión es del sistema con rol
    administrador, pero el envío queda atribuido a quien lo programó."""
    from routes.schemas import EnvioIn

    emisor = {"codigo": f.get("centro_codigo"), "phoneNumberId": f.get("wa_phone_id"),
              "phoneNumber": f.get("numero_emisor")}
    if not _emisor_vigente(emisor):
        motivo = "El número emisor cambió o dejó de estar configurado. Reprograma y confirma el emisor."
        _marcar_prog(f["id"], "error", motivo)
        _avisar_creador_prog(f, motivo)
        return

    amb_prog = f.get("ambiente") or "produccion"
    if _prog_es_base_desarrollo(f):
        cuenta = usuario_buscar((f.get("creador") or "").strip().lower()) or {}
        if cuenta.get("rol") not in ROLES_PRIVILEGIADOS:
            motivo = "No se envió: la base de desarrollo es exclusiva de administradores y desarrolladores."
            _marcar_prog(f["id"], "error", motivo)
            _avisar_creador_prog(f, motivo)
            return
    tabla_prog = f.get("tabla") or nombre_base(amb_prog)
    tabla_bloqueada = (
        tabla_prog if f.get("area_id") is not None or tabla_prog != "pacientes_dev"
        else None
    )
    bloqueo_desarrollo = _restriccion_envio_desarrollo(
        amb_prog, tabla_bloqueada)
    if bloqueo_desarrollo:
        _marcar_prog(f["id"], "error", bloqueo_desarrollo)
        _avisar_creador_prog(
            f, bloqueo_desarrollo,
            titulo="Tu envío programado fue bloqueado por el entorno",
            asunto=f"[SNW] Envío programado de {f.get('creador') or ''} bloqueado")
        return
    # Si ese día no queda cupo de Meta, no se manda nada: se avisa al creador
    # con cuántos hay disponibles y queda con el motivo a la vista.
    info_limite = _limite_mensajeria_info(amb_prog, emisor["phoneNumberId"])
    if info_limite and info_limite["disponibles"] <= 0:
        motivo = _motivo_cupo_meta(f, info_limite)
        _marcar_prog(f["id"], "error", motivo)
        _avisar_creador_prog(f, motivo)
        return

    plantilla = next((p for p in leer_plantillas() if p["id"] == f.get("plantilla_id")), None)
    try:
        if f.get("reservo_lista_id"):
            with conectar() as conn, conn.cursor() as cur:
                cur.execute("SELECT clinica_codigo FROM reservo_bases_contacto WHERE id=%s",
                            (f["reservo_lista_id"],))
                lista_actual = cur.fetchone()
            if not lista_actual or not plantilla or not mismo_centro(lista_actual["clinica_codigo"], emisor["codigo"]) \
                    or not mismo_centro(plantilla.get("centro_codigo"), emisor["codigo"]):
                raise HTTPException(422, detail="La clínica de la base, la plantilla y el emisor debe coincidir.")
        _validar_plantilla_programable(plantilla, f.get("area_id"),
                                      lista_reservo=bool(f.get("reservo_lista_id")))
    except HTTPException as e:
        _marcar_prog(f["id"], "error", e.detail)
        return

    # La lista se congeló al crear el programado. Se vuelve a validar aquí: si
    # alguno se dio de baja, queda fuera y se le avisa al creador (nunca se
    # escribe a quien pidió la baja).
    amb_q = "produccion" if f.get("area_id") is not None else amb_prog
    cohorte = _prog_destinatarios(f["id"])
    if not cohorte:
        motivo = ("No quedaron destinatarios preelegidos: la lista se vació antes de la hora "
                  "de envío. Reprograma el envío.")
        _marcar_prog(f["id"], "error", motivo)
        _avisar_creador_prog(f, motivo)
        return
    incluir_otras = bool(f.get("incluir_otras_plantillas"))
    vivos, excluidos = _revivir_destinatarios_prog(
        f.get("tabla") or nombre_base(amb_prog), amb_prog, amb_q,
        [p["id"] for p in cohorte], f.get("reservo_lista_id"), emisor,
        clave_unica=plantilla.get("clave") if incluir_otras else None)
    if not vivos:
        motivo = (f"Los {len(cohorte)} destinatarios preelegidos ya no son elegibles. "
                  "Revisa los envíos anteriores, las bajas y el estado de la base.")
        _marcar_prog(f["id"], "error", motivo)
        _avisar_creador_prog(f, motivo)
        return

    body = EnvioIn(
        ambiente=amb_prog,
        incluir_otras_plantillas=incluir_otras,
        plantilla_id=f["plantilla_id"],
        area_id=f.get("area_id"),
        limite=len(vivos),
        pacientes=[p["id"] for p in vivos],
        centro=emisor["codigo"],
        lista_reservo_id=f.get("reservo_lista_id"),
    )
    sesion_sistema = {
        "usuario": f.get("creador") or "sistema",
        "nombre": f.get("creador_nombre") or "Sistema",
        "rol": "administrador",
        "permisos": [],
        "programado_id": f["id"],
    }
    bg = BackgroundTasks()
    try:
        resp = iniciar_envio(body, bg, sesion_sistema)
    except HTTPException as e:
        if e.status_code == 409:
            # Base ocupada: se reintenta en el próximo ciclo.
            log_error(f"scheduler programado {f['id']}: reintento (409)", e)
            with conectar() as conn, conn.cursor() as cur:
                cur.execute(
                    "UPDATE envios_programados SET estado = 'aprobado' WHERE id = %s AND estado = 'enviando'",
                    (int(f["id"]),),
                )
                conn.commit()
            return
        if e.status_code == 429:
            # El cupo se agotó justo al lanzar: tampoco se reintenta en bucle,
            # se avisa al creador y queda con el motivo a la vista.
            info = _limite_mensajeria_actual(emisor["phoneNumberId"]) or {"tier": 0, "usados_24h": 0, "disponibles": 0}
            motivo = _motivo_cupo_meta(f, info)
            _marcar_prog(f["id"], "error", motivo)
            _avisar_creador_prog(f, motivo)
            return
        _marcar_prog(f["id"], "error", e.detail)
        return
    job_id = (resp or {}).get("job_id")
    if not job_id:
        _marcar_prog(f["id"], "error", "Sin destinatarios disponibles")
        return
    if job_id not in JOBS:
        if excluidos:
            _avisar_creador_prog(f, f"{len(excluidos)} pacientes excluidos al revalidar el envío.",
                                 titulo="Tu envío programado inició con menos destinatarios")
        return
    if excluidos:
        JOBS[job_id]["nota_programado"] = (
            f"{len(excluidos)} de {len(cohorte)} destinatarios preelegidos quedaron fuera "
            "por un envío anterior, una baja u otro cambio en la base.")
    _marcar_prog(f["id"], "enviando", "", job_id)
    threading.Thread(target=lambda: asyncio.run(bg()), daemon=True).start()
    if excluidos:
        _avisar_creador_prog(
            f, JOBS[job_id]["nota_programado"],
            titulo="Tu envío programado inició con menos destinatarios",
            asunto=f"[SNW] Envío programado de {f.get('creador') or ''}: {len(excluidos)} pacientes excluidos")


def _revisar_programados() -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM envios_programados"
            " WHERE estado = 'aprobado' AND programado_para <= NOW()"
            " ORDER BY programado_para LIMIT 10"
        )
        vencidos = cur.fetchall()
    for f in vencidos:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE envios_programados SET estado = 'enviando'"
                " WHERE id = %s AND estado = 'aprobado'",
                (int(f["id"]),),
            )
            conn.commit()
            if cur.rowcount != 1:
                continue
        with accion_de_error(f"procesar envío programado #{f['id']}"):
            try:
                _ejecutar_programado(f)
            except Exception as e:
                log_error(f"scheduler programado {f['id']}", e)
                _marcar_prog(f["id"], "error", str(e)[:255])


async def _loop_programados() -> None:
    await asyncio.sleep(10)
    while True:
        try:
            await asyncio.to_thread(_revisar_programados)
        except Exception as e:
            log_error("scheduler programados", e)
        await asyncio.sleep(30)


async def _loop_supresion() -> None:
    while True:
        try:
            await asyncio.to_thread(asegurar_tabla_supresion)
            await asyncio.to_thread(reintentar_pendientes)
            await asyncio.to_thread(limpiar_pares_vencidos)
        except Exception as e:
            log_error("scheduler supresión", e)
        await asyncio.sleep(60)


async def _procesar_cita_reagendar(cita: dict, plantillas_por_centro: dict) -> None:
    """Despacha una cita reservada con el motor oficial y sin emisor alternativo."""
    conexion_cerrojo = None
    try:
        if cita.get("modo_prueba"):
            paciente_reagendar.marcar_fallo(cita, "MODO_PRUEBA")
            return
        cfg = config_all(refresh=True)
        if (cfg.get("reagendar_envio_activo") != "true"
                or cfg.get("entorno") != "produccion"
                or cfg.get("metodo_envio") != "api_oficial"):
            paciente_reagendar.marcar_fallo(cita, "ENVIO_DESACTIVADO")
            return
        codigo = cita["centro_codigo"]
        canal = resolver_centro(codigo, cfg)
        plantilla = plantillas_por_centro[codigo]
        mapa_actual = json.loads(cfg.get("reagendar_plantillas_json") or "{}")
        if (not canal["configured"] or plantilla.get("centro_codigo") != codigo
                or mapa_actual.get(codigo) != plantilla.get("clave")
                or plantilla.get("whatsapp_template_status") != "APPROVED"
                or _aprobacion_plantilla(plantilla) != "aprobada"):
            paciente_reagendar.marcar_fallo(cita, "CANAL_NO_DISPONIBLE")
            return
        if not cita["paciente_telefono_normalizado"]:
            paciente_reagendar.marcar_fallo(cita, "NO_ELEGIBLE")
            return
        if cita.get("whatsapp_opt_out"):
            paciente_reagendar.marcar_fallo(cita, "PACIENTE_DE_BAJA")
            return
        telefono = cita["paciente_telefono_normalizado"]
        servicio = WhatsAppService(phone_number_id=canal["phoneNumberId"])
        if await asyncio.to_thread(esta_suprimido, telefono):
            paciente_reagendar.marcar_fallo(cita, "PACIENTE_ELIMINADO")
            return
        if await asyncio.to_thread(esta_de_baja, telefono):
            paciente_reagendar.marcar_fallo(cita, "PACIENTE_DE_BAJA")
            return
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM paciente_reagendar"
                        " WHERE paciente_telefono_normalizado=%s AND whatsapp_opt_out=1 LIMIT 1",
                        (telefono,))
            if (cur.fetchone() or any(p.get("whatsapp_opt_out")
                                      for p in servicio._pacientes_con_tel(cur, telefono))):
                paciente_reagendar.marcar_fallo(cita, "PACIENTE_DE_BAJA")
                return
        vista = presentar_plantilla(
            plantilla, paciente_reagendar.variables_plantilla_reagendar(cita))
        if vista["errores"]:
            paciente_reagendar.marcar_fallo(cita, "PLANTILLA_INVALIDA")
            return
        lote_id = paciente_reagendar.registrar_lote(cita, plantilla, canal)
        cita["envio_id"] = lote_id
        # Revalidar bajas inmediatamente antes del POST a Meta.
        if await asyncio.to_thread(esta_suprimido, telefono):
            paciente_reagendar.marcar_fallo(cita, "PACIENTE_ELIMINADO")
            return
        if await asyncio.to_thread(esta_de_baja, telefono):
            paciente_reagendar.marcar_fallo(cita, "PACIENTE_DE_BAJA")
            return
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM paciente_reagendar"
                        " WHERE paciente_telefono_normalizado=%s AND whatsapp_opt_out=1 LIMIT 1",
                        (telefono,))
            if cur.fetchone():
                paciente_reagendar.marcar_fallo(cita, "PACIENTE_DE_BAJA")
                return
        cfg_final = config_all(refresh=True)
        if (cfg_final.get("reagendar_envio_activo") != "true"
                or cfg_final.get("entorno") != "produccion"
                or cfg_final.get("metodo_envio") != "api_oficial"
                or json.loads(cfg_final.get("reagendar_plantillas_json") or "{}").get(codigo)
                != plantilla.get("clave")):
            paciente_reagendar.marcar_fallo(cita, "ENVIO_DESACTIVADO")
            return
        # Serializa el chequeo y el envío del mismo teléfono entre workers.
        conexion_cerrojo = conectar()
        clave_cerrojo = "reagendar:" + hashlib.sha256(telefono.encode()).hexdigest()[:48]
        with conexion_cerrojo.cursor() as cur:
            cur.execute("SELECT GET_LOCK(%s,0) AS adquirido", (clave_cerrojo,))
            if not cur.fetchone()["adquirido"]:
                paciente_reagendar.marcar_fallo(cita, "DESTINATARIO_OCUPADO", reintentar=True)
                return
            cur.execute("SELECT 1 FROM paciente_reagendar WHERE id=%s"
                        " AND reserva_token=%s AND estado_envio='PROCESANDO'",
                        (cita["id"], cita["reserva_token"]))
            if not cur.fetchone():
                return
            if reservas_programadas.telefono_reservado(cur, telefono):
                paciente_reagendar.marcar_fallo(
                    cita, "RESERVADO_PROGRAMADO", detalle="El número está reservado para un envío programado.")
                return
            if paciente_reagendar.reagendamiento_enviado_hoy(cur, telefono):
                paciente_reagendar.marcar_fallo(cita, "YA_ENVIADO_HOY")
                return
        precio = _precio_reagendamiento(plantilla)
        ok, message_id, error, resultado = await servicio.enviar(
            telefono, vista["cuerpo"], plantilla=plantilla,
            variables=vista["ejemplos"])
        if ok:
            paciente_reagendar.marcar_enviado(cita, canal, plantilla, vista["cuerpo"], message_id,
                                             precio=precio)
        else:
            paciente_reagendar.marcar_fallo(
                cita, "META_RECHAZO" if resultado == "failed" else "META_TEMPORAL",
                reintentar=resultado != "failed", detalle=servicio.ultimo_error_meta or error)
    except (ResultadoEnvioIncierto, httpx.TimeoutException, httpx.TransportError) as exc:
        log_error("reagendar: resultado incierto", exc)
        paciente_reagendar.marcar_fallo(cita, "RESULTADO_INCIERTO")
    except Exception as exc:
        # Si la excepción ocurrió después del POST, no se puede saber si Meta
        # aceptó el mensaje: detener para conciliación, nunca reintentar solo.
        log_error("reagendar: revisar envío", exc)
        paciente_reagendar.marcar_fallo(cita, "RESULTADO_INCIERTO")
    finally:
        if conexion_cerrojo is not None:
            conexion_cerrojo.close()
        if cita.get("lote_id"):
            await asyncio.to_thread(paciente_reagendar.completar_lote_si_corresponde,
                                    cita["lote_id"])


async def _loop_reagendar() -> None:
    agrupado = False
    lote_actual = None
    while True:
        try:
            if not agrupado:
                cantidad = await asyncio.to_thread(reagendar_batches.agrupar_existentes)
                if cantidad:
                    print(f"[REAGENDAMIENTOS] Historial agrupado: {cantidad} cargas/clínicas", flush=True)
                agrupado = True
            await asyncio.to_thread(paciente_reagendar.recuperar_abandonados)
            cfg = config_all(refresh=True)
            if (cfg.get("reagendar_envio_activo") == "true"
                    and cfg.get("entorno") == "produccion"
                    and cfg.get("metodo_envio") == "api_oficial"):
                mapa = json.loads(cfg.get("reagendar_plantillas_json") or "{}")
                disponibles = {}
                for p in leer_plantillas():
                    codigo = p.get("centro_codigo")
                    if (codigo in mapa and mapa[codigo] == p.get("clave")
                            and p.get("whatsapp_template_status") == "APPROVED"
                            and _aprobacion_plantilla(p) == "aprobada"
                            and not p.get("especial")
                            and not _es_plantilla_protegida(p)
                            and (not p.get("encabezado_media_id")
                                 or p.get("encabezado_meta_registrado"))):
                        disponibles[codigo] = p
                cita = await asyncio.to_thread(
                    paciente_reagendar.reclamar_pendiente, list(disponibles), lote_id=lote_actual)
                if not cita and lote_actual is not None:
                    lote_actual = None
                    cita = await asyncio.to_thread(paciente_reagendar.reclamar_pendiente, list(disponibles))
                if cita:
                    lote_actual = cita["lote_id"]
                    with accion_de_error("procesar envío de reagendamiento"):
                        await _procesar_cita_reagendar(cita, disponibles)
                    continue
        except Exception as exc:
            log_error("scheduler reagendar", exc)
        await asyncio.sleep(30)


async def _loop_retencion_datos() -> None:
    """Limpieza de retención diaria en horario de baja actividad de Chile."""
    espera = await asyncio.to_thread(retencion_datos.segundos_hasta_limpieza_diaria)
    while True:
        await asyncio.sleep(espera)
        try:
            with accion_de_error("limpieza diaria de retención de datos"):
                await asyncio.to_thread(retencion_datos.asegurar_esquema)
                resultado = await asyncio.to_thread(retencion_datos.ejecutar_limpieza)
            if resultado.get("errores"):
                print("[RETENCIÓN DE DATOS] Hubo errores; se reintentará en la próxima ejecución.",
                      flush=True)
            espera = (15 * 60 if resultado.get("requiere_continuar") else
                      await asyncio.to_thread(retencion_datos.segundos_hasta_limpieza_diaria))
        except Exception as exc:
            log_error("limpieza diaria de retención de datos", exc)
            espera = await asyncio.to_thread(retencion_datos.segundos_hasta_limpieza_diaria)


def _recuperar_intereses_envio_265() -> None:
    """Recuperación puntual de la campaña SMPT del 30 de noviembre de 2026."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT l.id, cm.mensaje_id, cm.telefono_paciente, cm.tipo, cm.accion_boton, cm.texto"
                " FROM envios e JOIN log_envios l ON l.envio_id=e.id"
                " JOIN whatsapp_conversaciones_mensajes cm ON cm.wa_phone_id=l.wa_phone_id"
                " AND cm.telefono_paciente=l.numero_telefono AND cm.recibido>=l.fecha_hora"
                " WHERE e.id=265 AND e.centro_codigo='SMPT' AND e.area_id=52"
                " AND e.fecha_hora>='2026-11-30' AND e.fecha_hora<'2026-12-01'"
                " AND cm.centro_codigo='SMPT' AND l.estado_envio='enviado'"
                " AND l.whatsapp_message_id IS NOT NULL"
                " AND cm.recibido>NOW()-INTERVAL 24 HOUR AND cm.recibido<=NOW()"
                " AND NOT EXISTS (SELECT 1 FROM log_envios otra WHERE otra.numero_telefono=l.numero_telefono"
                " AND otra.wa_phone_id=l.wa_phone_id AND otra.id>l.id AND otra.envio_id IS NOT NULL"
                " AND otra.estado_envio='enviado')"
                " ORDER BY cm.recibido, cm.mensaje_id"
            )
            mensajes = cur.fetchall()
        interesados = {}
        for m in mensajes:
            tel = m["telefono_paciente"]
            accion, texto = m["accion_boton"], m["texto"] or ""
            if (accion in ("baja", "desinteres") or WhatsAppService._es_baja(texto)
                    or whatsapp_service.es_mensaje_no_interes(texto)):
                interesados.pop(tel, None)
            elif accion == "interes" or (not accion and m["tipo"] in ("text", "button", "interactive")
                                         and whatsapp_service.es_mensaje_interes(texto)):
                interesados[tel] = m
        enviados = 0
        for tel, m in interesados.items():
            try:
                pac, emisor, tabla, referencia = _contexto_callcenter_manual(265, m["id"], "produccion")
                if emisor["codigo"] != "SMPT":
                    continue
                with conectar() as conn, conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM log_envios WHERE numero_telefono=%s AND wa_phone_id=%s"
                                " AND id>%s AND plantilla_clave=%s AND estado_envio='enviado' LIMIT 1",
                                (tel, emisor["phoneNumberId"], m["id"], CALL_CENTER_CLAVE))
                    if cur.fetchone():
                        continue
                clave = uuid.uuid5(uuid.NAMESPACE_URL, f"snw:smpt:interes:265:{tel}")
                if not _reservar_respuesta_manual(clave, m["id"], m["mensaje_id"], "interes",
                                                  "SMPT", "recuperacion_265"):
                    continue
                resultado = _despachar_call_center(pac, "produccion", tabla=tabla, emisor_forzado=emisor,
                                                    referencia=referencia, propagar_incierto=True)
                _terminar_respuesta_manual(clave, "aceptado" if resultado["ok"] else "error",
                                          resultado.get("message_id"))
                if resultado["ok"]:
                    enviados += 1
                else:
                    log_error(f"recuperación 265: botón no aceptado para registro {m['id']}")
            except HTTPException as exc:
                print(f"[RECUPERACIÓN 265] Registro {m['id']} omitido: {exc.detail}", flush=True)
            except Exception as exc:
                log_error(f"recuperación 265: revisar registro {m['id']}", exc, solo_tipo=True)
        print(f"[RECUPERACIÓN 265] Interesados encontrados: {len(interesados)}. Botones aceptados: {enviados}.",
              flush=True)
    except Exception as exc:
        log_error("recuperación de interesados del envío 265", exc, solo_tipo=True)


_tareas_locales = []


@app.on_event("startup")
async def _arrancar_scheduler_programados() -> None:
    instalar_registro_errores()
    if await asyncio.to_thread(reservo_pacientes.tablas_disponibles):
        await asyncio.to_thread(reservo_bases.integrar_bases)
    # El backfill debe terminar antes de habilitar los workers de envío y
    # sincronización de Reservo; varias instancias se coordinan en MySQL.
    await asyncio.to_thread(asegurar_tabla_supresion)
    await asyncio.to_thread(migrar_huellas_baja_existentes)
    from zoneinfo import ZoneInfo
    hoy = datetime.datetime.now(ZoneInfo("America/Santiago")).date()
    if datetime.date(2026, 11, 30) <= hoy <= datetime.date(2026, 12, 1):
        asyncio.create_task(asyncio.to_thread(_recuperar_intereses_envio_265))
    try:
        await asyncio.to_thread(retencion_datos.asegurar_esquema)
    except Exception as exc:
        log_error("preparar esquema de retención de datos", exc)
    await asyncio.to_thread(cola.preparar)
    cfg = await asyncio.to_thread(_ajustar_rendimiento)
    cola.deteniendo.clear()
    _tareas_locales.append(asyncio.create_task(loop_metricas()))
    if cfg.get("procesos_separados") == "true":
        procesos.iniciar()
    else:
        for rol in ("reservo", "envios", "interno"):
            _tareas_locales.extend(await _tareas_rol(rol))


def _ajustar_rendimiento():
    global MAX_SOLICITUDES_SIMULTANEAS_POR_NUMERO
    cfg = config_all(refresh=True)
    almacenamiento.configurar_pool(cfg)
    MAX_SOLICITUDES_SIMULTANEAS_POR_NUMERO = limites.valor(cfg, "envio_concurrencia")
    cola.habilitada = True
    return cfg


async def _tareas_rol(rol):
    if rol == "interno":
        tareas = [clinimetrics.loop(sys.modules[__name__]), _loop_retencion_datos(), sincronizar_estados.loop_diario(), prepago.loop_recordatorios(),
                  _loop_ventanas_consulta(), _loop_supresion()]
    elif rol == "envios":
        tareas = [_loop_programados(), _loop_reagendar(), cola.loop(sys.modules[__name__])]
    elif await asyncio.to_thread(reservo_pacientes.tablas_disponibles):
        tareas = [reservo_pacientes.loop_trabajos(), recuperacion_pacientes.loop_trabajos(),
                  recuperacion_pacientes.loop_revision_contactos(),
                  recuperacion_pacientes.loop_consultas_tratamientos(), citas_usuario.loop_trabajos()]
    else:
        print("[RESERVO] Worker inactivo: falta instalar el esquema.", flush=True)
        tareas = []
    return [asyncio.create_task(tarea) for tarea in tareas]


@app.on_event("shutdown")
async def _cerrar_trabajadores():
    cola.deteniendo.set()
    await procesos.cerrar()
    for tarea in _tareas_locales:
        tarea.cancel()
    await asyncio.gather(*_tareas_locales, return_exceptions=True)
    _tareas_locales.clear()


_HISTORIAL_LOTE_VISIBLE = (
    "(e.programado_id IS NULL OR e.estado <> 'cancelado' OR COALESCE(e.enviados, 0) > 0"
    " OR EXISTS (SELECT 1 FROM log_envios l WHERE l.envio_id = e.id"
    " AND (l.estado_envio = 'enviado' OR l.whatsapp_message_id IS NOT NULL)))"
)
_HISTORIAL_PROGRAMADO_SIN_CANCELAR = "p.estado <> 'cancelado'"


def listar_historial(q: str | None = Query(None), estado: str | None = Query(None),
                     ambiente: str = Query("produccion"),
                     area_id: int | None = Query(None),
                     tabla: str | None = Query(None),
                     origen: str = Query("todos"),
                     centro: str = Query("todos"),
                     sesion: dict = Depends(exigir("historial"))):
    centro = centro if isinstance(centro, str) else "todos"
    if centro != "todos" and centro not in catalogo_centros():
        raise HTTPException(422, detail="Centro emisor inválido.")
    if origen not in ("todos", "manual", "programado", "reagendamiento"):
        raise HTTPException(422, detail="Tipo de envío inválido.")
    if not tabla and ambiente == "desarrollo":
        _exigir_base_desarrollo(sesion, ambiente)
    cols_env = columnas_tabla("envios", "produccion")
    com_col = "comentario" if "comentario" in cols_env else "NULL AS comentario"
    esp_col = "area_id" if "area_id" in cols_env else "NULL AS area_id"
    tab_col = "tabla_pacientes" if "tabla_pacientes" in cols_env else "NULL AS tabla_pacientes"
    prog_col = "programado_id" if "programado_id" in cols_env else "NULL AS programado_id"
    prog_fecha = ("(SELECT p.programado_para FROM envios_programados p"
                  " WHERE p.id = e.programado_id) AS fecha_prevista"
                  if "programado_id" in cols_env else "NULL AS fecha_prevista")
    sql = ("SELECT id, base_datos, plantilla_clave, plantilla_nombre, total_pacientes,"
           f" enviados, fallidos, invalidos, estado, {com_col}, {esp_col}, {tab_col},"
           f" {prog_col}, {prog_fecha}, centro_codigo, numero_emisor, fecha_hora FROM envios e")
    condiciones: list[str] = ["NOT EXISTS (SELECT 1 FROM reagendar_envios_agrupados ag WHERE ag.envio_id=e.id)"]
    if "programado_id" in cols_env:
        condiciones.append(_HISTORIAL_LOTE_VISIBLE)
    args: list = []
    base_reservo = _base_reservo_por_nombre(tabla) if tabla else None
    if centro != "todos":
        condiciones.append("centro_codigo = %s")
        args.append(centro)

    if origen == "reagendamiento":
        condiciones.append("base_datos = 'paciente_reagendar'")
    elif origen in ("manual", "programado"):
        condiciones.append("(base_datos IS NULL OR base_datos <> 'paciente_reagendar')")
        if "programado_id" in cols_env:
            condiciones.append("programado_id IS NOT NULL" if origen == "programado"
                               else "programado_id IS NULL")
        elif origen == "programado":
            condiciones.append("1 = 0")

    # envios es una única tabla; 'base_datos' guarda 'pacientes_dev',
    # 'pacientes_prod' o la tabla de una area (con area_id).
    # El selector único de base de datos filtra por tabla física exacta:
    # legacy dev/prod solo admin/dev; tablas de área, quien tenga el área
    # (el historial de un área eliminada lo ven solo admin/dev).
    if tabla:
        if base_reservo:
            if not _es_privilegiado(sesion):
                raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
        elif not servicio_areas.tabla_valida(tabla):
            raise HTTPException(422, detail="Base de datos inválida.")
        elif tabla in ("pacientes_dev", "pacientes_prod"):
            if not _es_privilegiado(sesion):
                raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
        elif not base_reservo:
            esp_tabla = servicio_areas.area_por_tabla(tabla)
            if esp_tabla is None:
                if not _es_privilegiado(sesion):
                    raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
                if not servicio_areas.tabla_fisica_existe(tabla):
                    raise HTTPException(404, detail="Base de datos no encontrada.")
            else:
                _exigir_area(sesion, esp_tabla["id"])  # 404 si no existe, 403 si no asignada
        condiciones.append("base_datos = %s")
        args.append(tabla)
    elif ambiente != "todos":
        if origen == "reagendamiento":
            if ambiente != "produccion":
                condiciones.append("1 = 0")
        else:
            condiciones.append("base_datos = %s")
            args.append(nombre_base(ambiente))

    if _es_privilegiado(sesion):
        if area_id is not None:
            _exigir_area(sesion, area_id)  # 404 si no existe
            if "area_id" in cols_env:
                condiciones.append("area_id = %s")
                args.append(int(area_id))
    else:
        permitidas = list(sesion.get("area_ids") or [])
        if area_id is not None:
            _exigir_area(sesion, area_id)  # 403 si no asignada
            if "area_id" in cols_env:
                condiciones.append("area_id = %s")
                args.append(int(area_id))
        elif "area_id" in cols_env:
            # Sin filtro: solo sus areas. Las filas legacy (NULL, de
            # las tablas compartidas dev/prod) las ven solo admin/dev.
            if not permitidas:
                return []
            placeholders = ", ".join("%s" for _ in permitidas)
            condiciones.append(f"area_id IN ({placeholders})")
            args.extend(permitidas)

    if q and q.strip():
        like = f"%{q.strip()}%"
        condiciones.append(
            "(base_datos LIKE %s OR plantilla_clave LIKE %s OR plantilla_nombre LIKE %s)"
        )
        args += [like, like, like]

    if condiciones:
        sql += " WHERE " + " AND ".join(condiciones)
    sql += " ORDER BY COALESCE(fecha_prevista, fecha_hora) DESC, id DESC LIMIT 300"

    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(sql, tuple(args) or None)
        filas = list(cur.fetchall() or [])

    for f in filas:
        fecha_lote = f.pop("fecha_hora")
        f["_orden"] = f.pop("fecha_prevista", None) or fecha_lote
        f["origen"] = "programado" if f.pop("programado_id", None) is not None else "manual"

    # Los programados con lote ejecutado ya están en `envios`; no duplicarlos.
    if origen in ("todos", "programado"):
        with conectar() as conn, conn.cursor() as cur:
            sin_lote = (" AND NOT EXISTS (SELECT 1 FROM envios e WHERE e.programado_id = p.id)"
                        if "programado_id" in cols_env else "")
            cur.execute(
                f"SELECT p.* FROM envios_programados p WHERE {_HISTORIAL_PROGRAMADO_SIN_CANCELAR}"
                + sin_lote + " ORDER BY p.programado_para DESC, p.id DESC LIMIT 300"
            )
            programados = list(cur.fetchall() or [])
        for g in programados:
            if not _prog_visible(sesion, g):
                continue
            if base_reservo:
                if int(g.get("reservo_lista_id") or 0) != int(base_reservo["id"]):
                    continue
            elif tabla and (g.get("tabla") or "") != tabla:
                continue
            if not tabla and ambiente != "todos" and (g.get("ambiente") or "produccion") != ambiente:
                continue
            if area_id is not None and g.get("area_id") != int(area_id):
                continue
            if centro != "todos" and g.get("centro_codigo") != centro:
                continue
            if q and q.strip():
                qq = q.strip().lower()
                if qq not in (g.get("tabla") or "").lower() \
                        and qq not in (g.get("plantilla_nombre") or "").lower():
                    continue
            g["_orden"] = g.get("programado_para")
            g["origen"] = "programado"
            g["_sin_lote"] = True
            filas.append(g)

    return _presentar_historial(filas, sesion, limite=300)


def _presentar_historial(filas: list[dict], sesion: dict, limite: int | None = None) -> list[dict]:
    filas.sort(key=lambda r: (r["_orden"] is not None, r["_orden"]), reverse=True)
    if limite is not None:
        filas = filas[:limite]
    resumenes_reagendar = reagendar_batches.resumenes([
        f["id"] for f in filas if f.get("base_datos") == "paciente_reagendar" and not f.get("_sin_lote")])
    for fila in filas:
        if fila.get("id") in resumenes_reagendar:
            fila.update(resumenes_reagendar[fila["id"]])
    ids_lote = {f["id"] for f in filas if not f.get("_sin_lote")}
    with JOBS_LOCK:
        trabajos = {j.get("envio_id"): (jid, dict(j))
                    for jid, j in JOBS.items() if j.get("envio_id") in ids_lote}
    trabajos.update({j["envio_id"]: (jid, j) for jid, j in cola.consultar().items() if j["envio_id"] in ids_lote})
    pendientes = {p.get("envio_id") for p in PENDIENTES.values()
                  if p.get("estado") == "pendiente" and p.get("envio_id") in ids_lote}
    centros = catalogo_centros(incluir_inactivas=True) if filas else {}
    for f in filas:
        f["centro"] = ("Clínica simulada" if f.get("base_datos") == "simulacion" else
                       centros.get(f.get("centro_codigo"), "Emisor histórico no identificado"))
        orden = f.pop("_orden", None)
        if f.pop("_sin_lote", False):
            f["puede_cancelar"] = _puede_cancelar_programado(f, sesion)
            if f.get("estado") == "enviando":
                f["estado"] = "en_progreso"
            f["id"] = f"prog-{f['id']}"
            f["base_datos"] = f.get("tabla") or ""
            f["plantilla_clave"] = ""
            f["plantilla_nombre"] = f.get("plantilla_nombre") or ""
            f["total_pacientes"] = f.get("total_pacientes", 0) or 0
            f["enviados"] = f.get("enviados", 0) or 0
            f["fallidos"] = f.get("fallidos", 0) or 0
            f["invalidos"] = 0
            f["comentario"] = f.get("motivo") or ""
            f["tabla_pacientes"] = f.get("tabla") or ""
            f["fecha"] = orden.strftime("%d-%m-%Y %H:%M") if orden else "—"
            for k in ("tabla", "ambiente", "plantilla_id", "plantilla", "limite",
                      "programado_para", "creador", "creador_nombre", "creado",
                      "decidido_por", "motivo", "token"):
                f.pop(k, None)
            f["job_id"] = f.get("job_id") or ""
        else:
            f["fecha"] = orden.strftime("%d-%m-%Y %H:%M") if orden else "—"
            f.pop("fecha_hora", None)
            jid, job = trabajos.get(f["id"], (None, None))
            if job and job.get("estado") in ESTADOS_ENVIO_EN_CURSO:
                # Lote con job activo: se muestra En progreso (no Completado).
                f["estado"] = "en_progreso"
                for cuenta in ("enviados", "fallidos", "invalidos"):
                    f[cuenta] = job.get(cuenta, f.get(cuenta, 0))
                f["job_id"] = jid
                f["puede_cancelar"] = bool(job and _puede_controlar_job(sesion, job))
            else:
                f["job_id"] = ""
                f["puede_cancelar"] = False
                if job and job.get("estado") in ("error", "cancelado", "completado"):
                    f["estado"] = job["estado"]
                    for cuenta in ("enviados", "fallidos", "invalidos"):
                        f[cuenta] = job.get(cuenta, f.get(cuenta, 0))
                elif f.get("estado") == "completado" and f.get("total_pacientes", 0) > 0 \
                        and sum(int(f.get(c) or 0) for c in ("enviados", "fallidos", "invalidos")) \
                        < int(f["total_pacientes"]):
                    # Lote antiguo sin actualización final: no presentar un
                    # resultado exitoso que la base no puede demostrar.
                    f["estado"] = "pendiente" if f["id"] in pendientes else "sin_confirmar"
        # Aplicar también a registros antiguos al leerlos, sin alterar un
        # trabajo activo ni ocultar una cancelación o un error ya registrado.
        if (f.get("estado") in ("completado", "sin_confirmar")
                and int(f.get("total_pacientes") or 0) > 0
                and int(f.get("fallidos") or 0) * 2 > int(f["total_pacientes"])):
            f["estado"] = "error"
    return filas


def _fuentes_historial_pagina(sesion: dict, ambiente: str, area_id: int | None,
                             tabla: str | None, origen: str, q: str,
                             cols_env: set[str], centro: str = "todos") -> tuple[str, tuple]:
    """Une solo claves/fechas visibles; los detalles se buscan tras paginar."""
    if origen not in ("todos", "manual", "programado", "reagendamiento"):
        raise HTTPException(422, detail="Tipo de envío inválido.")
    if centro != "todos" and centro not in catalogo_centros():
        raise HTTPException(422, detail="Centro emisor inválido.")
    if not tabla and ambiente == "desarrollo":
        _exigir_base_desarrollo(sesion, ambiente)
    base_reservo = _base_reservo_por_nombre(tabla) if tabla else None
    if tabla:
        if base_reservo:
            if not _es_privilegiado(sesion):
                raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
        elif not servicio_areas.tabla_valida(tabla):
            raise HTTPException(422, detail="Base de datos inválida.")
        elif tabla in ("pacientes_dev", "pacientes_prod"):
            if not _es_privilegiado(sesion):
                raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
        elif not base_reservo:
            esp = servicio_areas.area_por_tabla(tabla)
            if esp is None:
                if not _es_privilegiado(sesion):
                    raise HTTPException(403, detail="No tienes acceso a esta base de datos.")
                if not servicio_areas.tabla_fisica_existe(tabla):
                    raise HTTPException(404, detail="Base de datos no encontrada.")
            else:
                _exigir_area(sesion, esp["id"])
    if area_id is not None:
        _exigir_area(sesion, area_id)

    privilegiado = _es_privilegiado(sesion)
    permitidas = list(sesion.get("area_ids") or [])
    sql_partes = []
    argumentos = []
    like = f"%{q.strip()}%" if q.strip() else None

    if origen != "programado" or "programado_id" in cols_env:
        cond_e, args_e = ["NOT EXISTS (SELECT 1 FROM reagendar_envios_agrupados ag WHERE ag.envio_id=e.id)"], []
        if "programado_id" in cols_env and origen not in ("manual", "reagendamiento"):
            cond_e.append(_HISTORIAL_LOTE_VISIBLE)
        if origen == "reagendamiento":
            cond_e.append("e.base_datos = 'paciente_reagendar'")
        elif origen in ("manual", "programado"):
            cond_e.append("(e.base_datos IS NULL OR e.base_datos <> 'paciente_reagendar')")
            if origen == "manual" and "programado_id" in cols_env:
                cond_e.append("e.programado_id IS NULL")
            elif origen == "programado":
                cond_e.append("e.programado_id IS NOT NULL")
        if centro != "todos":
            cond_e.append("e.centro_codigo = %s")
            args_e.append(centro)
        if tabla:
            cond_e.append("e.base_datos = %s")
            args_e.append(tabla)
        elif ambiente != "todos":
            if origen == "reagendamiento":
                if ambiente != "produccion":
                    cond_e.append("1 = 0")
            else:
                cond_e.append("e.base_datos = %s")
                args_e.append(nombre_base(ambiente))
        if area_id is not None and "area_id" in cols_env:
            cond_e.append("e.area_id = %s")
            args_e.append(int(area_id))
        if not privilegiado:
            if "area_id" not in cols_env or not permitidas:
                cond_e.append("1 = 0")
            elif area_id is None:
                marcadores = ", ".join("%s" for _ in permitidas)
                cond_e.append(f"e.area_id IN ({marcadores})")
                args_e.extend(permitidas)
        if like:
            cond_e.append("(e.base_datos LIKE %s OR e.plantilla_clave LIKE %s"
                          " OR e.plantilla_nombre LIKE %s)")
            args_e.extend((like, like, like))
        if "programado_id" in cols_env and origen not in ("manual", "reagendamiento"):
            fecha_e = "COALESCE(pp.programado_para, e.fecha_hora)"
            join_e = " LEFT JOIN envios_programados pp ON pp.id = e.programado_id"
        else:
            fecha_e = "e.fecha_hora"
            join_e = ""
        sql_partes.append("SELECT 0 AS tipo, e.id AS id,"
                          f" {fecha_e} AS fecha_orden FROM envios e{join_e}"
                          + (" WHERE " + " AND ".join(cond_e) if cond_e else ""))
        argumentos.extend(args_e)

    if origen in ("todos", "programado"):
        cond_p, args_p = [_HISTORIAL_PROGRAMADO_SIN_CANCELAR], []
        if centro != "todos":
            cond_p.append("p.centro_codigo = %s")
            args_p.append(centro)
        if "programado_id" in cols_env:
            cond_p.append("NOT EXISTS (SELECT 1 FROM envios e WHERE e.programado_id = p.id)")
        if base_reservo:
            cond_p.append("p.reservo_lista_id = %s")
            args_p.append(int(base_reservo["id"]))
        elif tabla:
            cond_p.append("p.tabla = %s")
            args_p.append(tabla)
        elif ambiente != "todos":
            cond_p.append("p.ambiente = %s")
            args_p.append(ambiente)
        if area_id is not None:
            cond_p.append("p.area_id = %s")
            args_p.append(int(area_id))
        if not privilegiado:
            if not permitidas and area_id is None:
                cond_p.append("1 = 0")
            cond_p.append("NOT (p.ambiente = 'desarrollo' AND p.area_id IS NULL)")
            if sesion.get("rol") != "supervisor":
                yo = (sesion.get("usuario") or "").strip().lower()
                if permitidas:
                    marcadores = ", ".join("%s" for _ in permitidas)
                    cond_p.append(f"(TRIM(LOWER(p.creador)) = %s OR p.area_id IN ({marcadores}))")
                    args_p.extend((yo, *permitidas))
                else:
                    cond_p.append("TRIM(LOWER(p.creador)) = %s")
                    args_p.append(yo)
        if like:
            cond_p.append("(p.tabla LIKE %s OR p.plantilla_nombre LIKE %s)")
            args_p.extend((like, like))
        sql_partes.append("SELECT 1 AS tipo, p.id AS id,"
                          " p.programado_para AS fecha_orden"
                          " FROM envios_programados p"
                          + (" WHERE " + " AND ".join(cond_p) if cond_p else ""))
        argumentos.extend(args_p)
    return " UNION ALL ".join(sql_partes), tuple(argumentos)


def bases_filtro_historial(sesion: dict = Depends(exigir("historial"))) -> list[dict]:
    """Devuelve solo las etiquetas y claves que necesita el filtro."""
    privilegiado = _es_privilegiado(sesion)
    ids = tuple(sesion.get("area_ids") or ())
    if not privilegiado and not ids:
        return []
    with conectar() as conn, conn.cursor() as cur:
        filtro = "" if privilegiado else " WHERE id IN (" + ", ".join(["%s"] * len(ids)) + ")"
        cur.execute(
            "SELECT nombre_tabla_base AS tabla, CONCAT(nombre_visible, ' (', nombre_tabla_base, ')') AS nombre"
            " FROM areas" + filtro + " ORDER BY nombre_visible",
            () if privilegiado else ids,
        )
        bases = list(cur.fetchall())
        if privilegiado:
            cur.execute(
                "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()"
                " AND TABLE_NAME='reservo_bases_contacto' AND COLUMN_NAME='area_id'"
            )
            if cur.fetchone():
                cur.execute("SELECT nombre AS tabla, nombre FROM reservo_bases_contacto"
                            " WHERE area_id IS NULL ORDER BY nombre")
                bases.extend(cur.fetchall())
            bases[:0] = [{"tabla": "pacientes_dev", "nombre": "Desarrollo (pacientes_dev)"},
                         {"tabla": "pacientes_prod", "nombre": "Producción (pacientes_prod)"}]
    return bases


def listar_historial_pagina(q: str = Query("", max_length=100),
                           ambiente: str = Query("produccion"),
                           area_id: int | None = Query(None),
                           tabla: str | None = Query(None),
                           origen: str = Query("todos"),
                           centro: str = Query("todos"),
                           pagina: int = Query(1, ge=1, le=1000000),
                           limite: int = Query(10, ge=10, le=100),
                           incluir_total: bool = Query(True),
                           sesion: dict = Depends(exigir("historial"))):
    cols_env = columnas_tabla("envios", "produccion")
    centro = centro if isinstance(centro, str) else "todos"
    union, args = _fuentes_historial_pagina(sesion, ambiente, area_id, tabla, origen, q, cols_env, centro)
    with conectar() as conn, conn.cursor() as cur:
        total = None
        if incluir_total:
            cur.execute(f"SELECT COUNT(*) AS total FROM ({union}) h", args)
            total = int((cur.fetchone() or {}).get("total") or 0)
        cur.execute(f"SELECT tipo, id FROM ({union}) h"
                    " ORDER BY fecha_orden DESC, tipo ASC, id DESC LIMIT %s OFFSET %s",
                    (*args, limite, (pagina - 1) * limite))
        claves = [(int(r["tipo"]), int(r["id"])) for r in (cur.fetchall() or [])]
        ids_e = [ident for tipo, ident in claves if tipo == 0]
        ids_p = [ident for tipo, ident in claves if tipo == 1]
        por_clave = {}
        if ids_e:
            com_col = "comentario" if "comentario" in cols_env else "NULL AS comentario"
            esp_col = "area_id" if "area_id" in cols_env else "NULL AS area_id"
            tab_col = "tabla_pacientes" if "tabla_pacientes" in cols_env else "NULL AS tabla_pacientes"
            prog_col = "programado_id" if "programado_id" in cols_env else "NULL AS programado_id"
            prog_fecha = ("(SELECT p.programado_para FROM envios_programados p"
                          " WHERE p.id = envios.programado_id) AS fecha_prevista"
                          if "programado_id" in cols_env else "NULL AS fecha_prevista")
            marcadores = ", ".join("%s" for _ in ids_e)
            cur.execute("SELECT id, base_datos, plantilla_clave, plantilla_nombre, total_pacientes,"
                        f" enviados, fallidos, invalidos, estado, {com_col}, {esp_col}, {tab_col},"
                        f" {prog_col}, {prog_fecha}, centro_codigo, numero_emisor, fecha_hora FROM envios"
                        f" WHERE id IN ({marcadores})", tuple(ids_e))
            for f in cur.fetchall() or []:
                fecha = f.pop("fecha_hora")
                f["_orden"] = f.pop("fecha_prevista", None) or fecha
                f["origen"] = "programado" if f.pop("programado_id", None) is not None else "manual"
                por_clave[(0, int(f["id"]))] = f
        if ids_p:
            marcadores = ", ".join("%s" for _ in ids_p)
            cur.execute(f"SELECT * FROM envios_programados WHERE id IN ({marcadores})", tuple(ids_p))
            for g in cur.fetchall() or []:
                if not _prog_visible(sesion, g):
                    continue
                g["_orden"] = g.get("programado_para")
                g["origen"] = "programado"
                g["_sin_lote"] = True
                por_clave[(1, int(g["id"]))] = g
    filas = [por_clave[clave] for clave in claves if clave in por_clave]
    return {"registros": _presentar_historial(filas, sesion), "total": total}


def _columnas_mensaje_detalle(compacto):
    # La tabla solo despliega el contenido de los fallos. La ventana de servicio
    # se comprueba al responder, sin consultar conversaciones por cada destinatario.
    if compacto:
        return ("CASE WHEN le.estado_whatsapp='failed' OR le.estado_envio IN ('error','numero_invalido')"
                " THEN le.mensaje END AS mensaje_enviado,")
    return ("le.mensaje AS mensaje_enviado,"
            " EXISTS (SELECT 1 FROM whatsapp_conversaciones_mensajes cm"
            " WHERE cm.wa_phone_id=BINARY le.wa_phone_id"
            " AND cm.telefono_paciente=BINARY le.numero_telefono"
            " AND cm.recibido > DATE_SUB(NOW(), INTERVAL 24 HOUR)"
            " AND cm.recibido <= NOW()) AS callcenter_ventana_abierta,")


def _detalle_historial_reagendar(envio_id: int, sesion: dict, *, compacto=False) -> list[dict]:
    if not _es_privilegiado(sesion):
        raise HTTPException(403, detail="No tienes acceso a este envío de reagendamiento.")
    with conectar("produccion") as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT le.id, le.nombre_paciente, le.numero_telefono, le.estado_envio,"
            f" le.estado_whatsapp, {_columnas_mensaje_detalle(compacto)} le.descripcion_error, le.fecha_hora,"
            " r.whatsapp_opt_out, r.id AS cita_id, r.centro_codigo,"
            " (SELECT i.accion FROM reagendar_interacciones i WHERE i.cita_id=r.id"
            " ORDER BY i.creado_en DESC, i.mensaje_id DESC LIMIT 1) AS ultima_accion,"
            " (SELECT COALESCE(NULLIF(cm.texto,''), CONCAT('[',cm.tipo,']'))"
            " FROM whatsapp_conversaciones_mensajes cm"
            " WHERE cm.wa_phone_id=BINARY le.wa_phone_id"
            " AND cm.telefono_paciente=BINARY le.numero_telefono"
            " AND cm.recibido >= le.fecha_hora"
            " AND NOT EXISTS (SELECT 1 FROM log_envios nx"
            " WHERE nx.envio_id IS NOT NULL AND nx.id>le.id"
            " AND nx.wa_phone_id=BINARY le.wa_phone_id"
            " AND nx.numero_telefono=BINARY le.numero_telefono"
            " AND nx.fecha_hora <= cm.recibido)"
            " ORDER BY cm.recibido DESC, cm.mensaje_id DESC LIMIT 1) AS mensaje_respuesta"
            " FROM log_envios le JOIN envios e ON e.id=le.envio_id"
            " LEFT JOIN paciente_reagendar r ON r.log_envio_id=le.id"
            " WHERE le.envio_id=%s AND e.base_datos='paciente_reagendar'"
            " AND NOT EXISTS (SELECT 1 FROM log_envios siguiente WHERE siguiente.envio_id=le.envio_id"
            " AND siguiente.numero_telefono=BINARY le.numero_telefono AND siguiente.id>le.id)"
            " ORDER BY le.id",
            (envio_id,))
        filas = list(cur.fetchall())
        cur.execute(
            "SELECT -r.id AS id, r.paciente_nombre AS nombre_paciente,"
            " r.paciente_telefono_normalizado AS numero_telefono,"
            " CASE WHEN r.estado_envio='ERROR' THEN 'error' ELSE 'pendiente' END AS estado_envio,"
            " NULL AS estado_whatsapp, NULL AS mensaje_enviado,"
            " COALESCE(NULLIF(r.ultimo_error_detalle,''), CASE r.ultimo_error_codigo"
            " WHEN 'META_RECHAZO' THEN 'Rechazo de Meta: sin motivo registrado'"
            " ELSE r.ultimo_error_codigo END) AS descripcion_error,"
            " r.importado_en AS fecha_hora,"
            " r.whatsapp_opt_out, NULL AS ultima_accion, NULL AS mensaje_respuesta"
            " FROM reagendar_batches b JOIN paciente_reagendar r ON r.lote_id=b.lote_id"
            " AND r.centro_codigo=b.centro_codigo WHERE b.envio_id=%s AND r.log_envio_id IS NULL"
            " AND r.modo_prueba=0 AND r.estado_envio<>'OMITIDO'"
            " AND r.paciente_telefono_normalizado IS NOT NULL ORDER BY r.id", (envio_id,))
        filas.extend(cur.fetchall())
    completos = tiene_permiso(sesion, "pacientes_ver_datos")
    permiso_cc = tiene_permiso(sesion, "call_center")
    for fila in filas:
        mensaje = fila.get("mensaje_respuesta") or ""
        accion = fila.pop("ultima_accion", None)
        baja = fila.pop("whatsapp_opt_out", False) or accion == "BAJA"
        desinteres = accion == "DESINTERES" or whatsapp_service.es_mensaje_no_interes(mensaje)
        interesado = not baja and not desinteres and (
            accion == "REAGENDAR" or paciente_reagendar.es_aceptacion_reagendar(mensaje)
            or es_mensaje_interes(mensaje))
        puede_enviar = bool(fila.pop("cita_id", None) and not baja and permiso_cc)
        centro = fila.pop("centro_codigo", None)
        fila.update({"paciente_id": None, "reagendamiento": True,
                     "chat_disponible": fila["id"] > 0,
                     "datos_completos": completos, "interesado": bool(interesado),
                     "respuesta_interes": bool(interesado), "puede_marcar_pendiente": False,
                     "puede_enviar_callcenter": puede_enviar,
                     "respuesta": "baja" if baja else "no_interesado" if desinteres
                     else "respondio" if mensaje or accion else "pendiente"})
        if not compacto:
            fila["callcenter_ventana_abierta"] = bool(fila.get("callcenter_ventana_abierta"))
            fila["mensaje_callcenter"] = _respuesta_sistema("reagendar_derivacion", centro) if puede_enviar else None
        fila["fecha"] = fila.pop("fecha_hora").strftime("%d-%m-%Y %H:%M")
        codigo = re.search(r"(?<!\d)(1\d{5})(?!\d)", fila.get("descripcion_error") or "")
        fila["codigo_error"] = codigo.group(1) if codigo else None
        if not completos:
            fila["nombre_paciente"] = _iniciales_paciente(fila.get("nombre_paciente"))
            fila["numero_telefono"] = _telefono_paciente_oculto(fila.get("numero_telefono"))
            for clave in ("mensaje_respuesta", "mensaje_enviado", "descripcion_error"):
                fila[clave] = None
    return filas


def mensajes_historial_reagendar(envio_id: int, registro_id: int,
                                sesion: dict = Depends(exigir("historial"))):
    if not _es_privilegiado(sesion) or not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para ver esta conversación.")
    envio_id = reagendar_batches.resolver_envio(envio_id)
    with conectar("produccion") as conn, conn.cursor() as cur:
        cur.execute("SELECT le.* FROM log_envios le JOIN envios e ON e.id=le.envio_id"
                    " WHERE le.id=%s AND le.envio_id=%s AND e.base_datos='paciente_reagendar'",
                    (registro_id, envio_id))
        origen = cur.fetchone()
        if not origen or not origen.get("wa_phone_id"):
            raise HTTPException(404, detail="Conversación de reagendamiento no encontrada.")
        args = (origen["wa_phone_id"], origen["numero_telefono"], origen["fecha_hora"])
        cur.execute("SELECT mensaje_id, tipo, texto, recibido, audio_media_id, audio_transcripcion FROM whatsapp_conversaciones_mensajes"
                    " WHERE wa_phone_id=%s AND telefono_paciente=%s AND recibido >= %s"
                    " ORDER BY recibido, mensaje_id LIMIT 500", args)
        entrantes = cur.fetchall()
        cur.execute("SELECT id, whatsapp_message_id, mensaje, plantilla_clave, estado_envio, fecha_hora"
                    " FROM log_envios WHERE wa_phone_id=%s AND numero_telefono=%s AND fecha_hora >= %s"
                    " AND COALESCE(plantilla_clave,'') NOT IN ('respuesta','ajuste_manual')"
                    " ORDER BY fecha_hora, id LIMIT 500", args)
        salientes = cur.fetchall()
    mensajes = [{"id": f["mensaje_id"], "texto": f.get("texto") or f"[{f.get('tipo') or 'mensaje'}]",
                 "direccion": "entrante", "fecha_dt": f["recibido"],
                 "interes": es_mensaje_interes(f.get("texto") or ""),
                 "etiquetas_editables": False,
                 "tipo": f.get("tipo"), "puede_transcribir": bool(f.get("audio_media_id")),
                 "transcripcion": f.get("audio_transcripcion")} for f in entrantes]
    vistos = set()
    for f in salientes:
        clave = f.get("whatsapp_message_id") or f"log-{f['id']}"
        if clave in vistos:
            continue
        vistos.add(clave)
        mensajes.append({"id": clave, "texto": f.get("mensaje") or "", "direccion": "saliente",
                         "plantilla": f.get("plantilla_clave"), "estado": f.get("estado_envio"),
                         "fecha_dt": f["fecha_hora"], "etiquetas_editables": False})
    mensajes.sort(key=lambda f: (f["fecha_dt"], f["direccion"]))
    for fila in mensajes:
        fila["fecha"] = fila.pop("fecha_dt").strftime("%d-%m-%Y %H:%M")
    ultimo_texto = (entrantes[-1].get("texto") or "") if entrantes else ""
    baja = WhatsAppService()._es_baja(ultimo_texto)
    no_interes = whatsapp_service.es_mensaje_no_interes(ultimo_texto)
    interesado = not baja and not no_interes and (
        es_mensaje_interes(ultimo_texto) or paciente_reagendar.es_aceptacion_reagendar(ultimo_texto))
    return {"paciente": {"id": None, "nombre": origen.get("nombre_paciente"), "apellido": "",
                         "telefono": origen["numero_telefono"], "interesado": bool(interesado),
                         "respuesta": "baja" if baja else "no_interesado" if no_interes
                         else "respondio" if entrantes else "pendiente"}, "mensajes": mensajes}


def mensajes_historial_reservo(envio_id: int, registro_id: int,
                               ambiente: str = Query("produccion"),
                               sesion: dict = Depends(exigir("historial"))):
    """Carga una conversación de Reservo desde el envío/lista que la originó.

    En Reservo, ``log_envios.paciente_id`` identifica una fila de
    ``reservo_lista_pacientes``; no es un id de la tabla legacy ``pacientes``.
    Por eso la consulta debe conservar el contexto de envío y lista.
    """
    ambiente = entorno_valido(ambiente)
    if not _es_privilegiado(sesion) or not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para ver esta conversación.")

    detalle = detalle_historial(str(envio_id), ambiente=ambiente, sesion=sesion)
    if not any(int(f.get("id") or 0) == int(registro_id) and f.get("es_reservo") for f in detalle):
        raise HTTPException(404, detail="Conversación de Reservo no encontrada en este envío.")

    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT le.id, le.nombre_paciente, le.numero_telefono, le.wa_phone_id,"
            " le.whatsapp_message_id, rp.nombre, rp.apellido, rp.telefono,"
            " rp.whatsapp_opt_out, rp.respuesta_manual, rp.interesado, rp.no_interesado"
            " FROM log_envios le JOIN envios e ON e.id=le.envio_id"
            " JOIN reservo_lista_pacientes rp ON rp.id=le.paciente_id"
            "  AND rp.lista_id=e.reservo_lista_id"
            " WHERE le.id=%s AND le.envio_id=%s"
            " AND COALESCE(le.tabla_pacientes,e.tabla_pacientes,e.base_datos)=%s",
            (registro_id, envio_id, reservo_pacientes.TABLA_LISTA_RESERVO),
        )
        origen = cur.fetchone()
        if not origen:
            raise HTTPException(404, detail="El paciente ya no está disponible en esta base de Reservo.")
        wa_phone_id = origen.get("wa_phone_id")
        telefono = normalizar_telefono(origen.get("telefono") or origen.get("numero_telefono") or "")
        if not wa_phone_id or not telefono:
            raise HTTPException(409, detail="Este envío no tiene datos suficientes para localizar la conversación.")

        cur.execute(
            "SELECT id, fecha_hora, mensaje, plantilla_clave, estado_envio, descripcion_error,"
            " whatsapp_message_id FROM log_envios"
            " WHERE BINARY wa_phone_id=BINARY %s AND numero_telefono=%s"
            " AND ((mensaje IS NOT NULL AND mensaje <> '') OR plantilla_clave='respuesta')"
            " AND COALESCE(plantilla_clave,'') <> 'ajuste_manual'"
            " ORDER BY id DESC LIMIT 500",
            (wa_phone_id, origen.get("numero_telefono")),
        )
        filas = list(reversed(cur.fetchall() or []))
        cur.execute(
            "SELECT mensaje_id, tipo, texto, recibido, audio_media_id, audio_transcripcion"
            " FROM whatsapp_conversaciones_mensajes WHERE tipo='audio'"
            " AND BINARY wa_phone_id=BINARY %s AND telefono_paciente=%s"
            " ORDER BY recibido DESC LIMIT 500",
            (wa_phone_id, telefono),
        )
        audios = list(reversed(cur.fetchall() or []))

        ids_entrantes = [f["id"] for f in filas if f.get("plantilla_clave") == "respuesta"]
        etiquetas_por_id = {}
        if ids_entrantes:
            marcas = ", ".join(["%s"] * len(ids_entrantes))
            cur.execute(
                f"SELECT log_envio_id, etiquetas, origen FROM respuesta_etiquetas"
                f" WHERE log_envio_id IN ({marcas})", ids_entrantes,
            )
            for fila in cur.fetchall() or []:
                try:
                    etiquetas = [e for e in json.loads(fila["etiquetas"])
                                 if e in ETIQUETAS_RESPUESTA]
                except (TypeError, ValueError):
                    etiquetas = []
                etiquetas_por_id[fila["log_envio_id"]] = {
                    "etiquetas": etiquetas,
                    "origen": "automatico" if fila.get("origen") == "automatico" else "manual",
                }

    ids_audio = {a["mensaje_id"] for a in audios}
    mensajes = []
    entrantes = []
    for fila in filas:
        entrante = (fila.get("plantilla_clave") or "") == "respuesta"
        if entrante:
            entrantes.append(fila)
            if fila.get("whatsapp_message_id") in ids_audio:
                continue
        texto = (fila.get("mensaje") or "").strip()
        etiquetas_info = etiquetas_por_id.get(fila["id"], {
            "etiquetas": list(etiquetas_automaticas(texto)), "origen": "automatico",
        }) if entrante else {"etiquetas": [], "origen": None}
        mensajes.append({
            "id": fila["id"],
            "fecha_dt": fila["fecha_hora"],
            "direccion": "entrante" if entrante else "saliente",
            "texto": texto or ("" if entrante else f"(plantilla: {fila.get('plantilla_clave') or '—'})"),
            "plantilla": None if entrante else fila.get("plantilla_clave"),
            "estado": fila.get("estado_envio"),
            "error": fila.get("descripcion_error"),
            "interes": entrante and es_mensaje_interes(texto),
            "etiquetas": etiquetas_info["etiquetas"],
            "origen_etiquetas": etiquetas_info["origen"],
            "etiquetas_editables": False,
        })
    for audio in audios:
        mensajes.append({**_presentar_audio(audio), "fecha_dt": audio.get("recibido")})
    mensajes.sort(key=lambda m: (m.get("fecha_dt") or datetime.datetime.min,
                                 m.get("direccion") or ""))
    for mensaje in mensajes:
        fecha = mensaje.pop("fecha_dt", None)
        mensaje["fecha"] = fecha.strftime("%d-%m-%Y %H:%M") if fecha else "01-01-1970 00:00"

    ultimo_texto = (entrantes[-1].get("mensaje") or "").strip() if entrantes else ""
    baja = bool(origen.get("whatsapp_opt_out")) or WhatsAppService()._es_baja(ultimo_texto)
    no_interes = bool(origen.get("no_interesado")) or whatsapp_service.es_mensaje_no_interes(ultimo_texto)
    interesado = bool(origen.get("interesado")) or (
        not baja and not no_interes and es_mensaje_interes(ultimo_texto))
    respuesta = (origen.get("respuesta_manual") or
                 ("baja" if baja else "no_interesado" if no_interes else
                  "respondio" if entrantes else "pendiente"))
    return {"paciente": {"id": None, "nombre": origen.get("nombre") or origen.get("nombre_paciente"),
                         "apellido": origen.get("apellido") or "", "telefono": telefono,
                         "interesado": bool(interesado), "respuesta": respuesta},
            "mensajes": mensajes}


def transcribir_audio_historial_reservo(envio_id: int, registro_id: int,
                                        body: TranscribirAudioIn,
                                        ambiente: str = Query("produccion"),
                                        sesion: dict = Depends(exigir("historial"))):
    datos = mensajes_historial_reservo(envio_id, registro_id, ambiente=ambiente, sesion=sesion)
    return _transcribir_audio_visible(datos, body, sesion)


def transcribir_audio_reagendar(envio_id: int, registro_id: int, body: TranscribirAudioIn,
                               sesion: dict = Depends(exigir("historial"))):
    datos = mensajes_historial_reagendar(envio_id, registro_id, sesion=sesion)
    return _transcribir_audio_visible(datos, body, sesion)


def detalle_historial(envio_id: str, ambiente: str = Query("produccion"),
                      sesion: dict = Depends(exigir("historial")), compacto: bool = False):
    if str(envio_id).startswith("prog-"):
        # Programado: sin detalle por paciente (aún no se ejecuta o nunca
        # generó lote); el frontend muestra el aviso de vacío.
        try:
            _f = _traer_programado(int(str(envio_id)[5:]))
        except (TypeError, ValueError):
            raise HTTPException(404, detail="Envío no encontrado")
        if not _prog_visible(sesion, _f):
            raise HTTPException(403, detail="No tienes acceso a este envío.")
        return []
    try:
        envio_id = int(envio_id)
    except (TypeError, ValueError):
        raise HTTPException(422, detail="Envío inválido.")
    # log_envios es única para todo el sistema; el detalle se busca por envio_id.
    # Para 'respuesta' se usa la señal EFECTIVA actual del paciente (respondió /
    # se dio de baja / sin respuesta), no el valor congelado en la fila de envío.
    # Autorización (Fase 2): el envío de una area lo ve quien tenga esa
    # area (o admin/dev); los envíos legacy, solo admin/dev.
    cols_env = columnas_tabla("envios", ambiente)
    esp_id_env = None
    tabla_env = None
    _e = {}
    if any(c in cols_env for c in ("base_datos", "area_id", "tabla_pacientes")):
        sel = ["base_datos"] if "base_datos" in cols_env else []
        if "area_id" in cols_env:
            sel.append("area_id")
        if "tabla_pacientes" in cols_env:
            sel.append("tabla_pacientes")
        if "reservo_lista_id" in cols_env:
            sel.append("reservo_lista_id")
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {', '.join(sel)} FROM envios WHERE id = %s", (envio_id,))
            _e = cur.fetchone() or {}
            esp_id_env = _e.get("area_id")
            tabla_env = _e.get("tabla_pacientes")
    # La autorización solo requiere comprobar el área, sin contar sus pacientes.
    if not _es_privilegiado(sesion):
        if esp_id_env is None or esp_id_env not in (sesion.get("area_ids") or []):
            raise HTTPException(403, detail="No tienes acceso a este envío.")
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM areas WHERE id=%s", (esp_id_env,))
            if not cur.fetchone():
                raise HTTPException(403, detail="No tienes acceso a este envío.")
    if _e.get("base_datos") == "paciente_reagendar":
        lote = reagendar_batches.resolver_envio(envio_id)
        if compacto:
            return _detalle_historial_reagendar(lote, sesion, compacto=True)
        return _detalle_historial_reagendar(lote, sesion)
    if tabla_env == reservo_pacientes.TABLA_LISTA_RESERVO and _e.get("reservo_lista_id"):
        t = reservo_pacientes.TABLA_LISTA_RESERVO
        es_reservo = True
    elif tabla_env and servicio_areas.tabla_valida(tabla_env) \
            and servicio_areas.tabla_fisica_existe(tabla_env):
        t = tabla_env
        es_reservo = False
    else:
        # Tabla legacy o de area eliminada: el join no encuentra filas
        # y el detalle usa la señal congelada en cada registro.
        t = tabla_pacientes(ambiente)
        tabla_env = None
        es_reservo = False
    tiene_opt = columna_existe(t, "whatsapp_opt_out", ambiente)
    tiene_int = columna_existe(t, "interesado", ambiente)
    re_expr = expr_respuesta_efectiva("pac", tiene_opt, columna_existe(t, "respuesta_manual", ambiente),
                                      tabla_log=t if (tabla_env and "tabla_pacientes" in columnas_tabla("log_envios", ambiente)) else None,
                                      tiene_interes=tiene_int and columna_existe(t, "no_interesado", ambiente),
                                      mostrar_no_interesado=True)
    int_expr = "COALESCE(pac.interesado, 0)" if tiene_int else "0"
    estado_paciente_expr = "pac.estado" if columna_existe(t, "estado", ambiente) else "NULL"
    if "tabla_pacientes" in columnas_tabla("log_envios", ambiente):
        cond_r, args_r = (("AND r.tabla_pacientes = %s", (tabla_env,)) if tabla_env
                          else ("AND r.tabla_pacientes IS NULL", ()))
    else:
        cond_r, args_r = "", ()
    sql = (
        "SELECT le.id, le.paciente_id, le.nombre_paciente, le.numero_telefono, le.estado_envio,"
        f" le.estado_whatsapp, {_columnas_mensaje_detalle(compacto)} le.descripcion_error, le.fecha_hora,"
        " le.centro_codigo, le.wa_phone_id,"
        f" {estado_paciente_expr} AS estado_paciente,"
        "  (SELECT r.mensaje FROM log_envios r"
        "     WHERE r.paciente_id = le.paciente_id AND r.plantilla_clave = 'respuesta'"
        f"       {cond_r}"
        "       AND r.fecha_hora >= le.fecha_hora"
        "     ORDER BY r.id DESC LIMIT 1) AS mensaje_respuesta,"
        f" {int_expr} AS interesado,"
        f" (CASE WHEN pac.id IS NOT NULL THEN {re_expr}"
        "        ELSE COALESCE(le.respuesta, 'pendiente') END) AS respuesta"
        f" FROM log_envios le LEFT JOIN {t} pac ON pac.id = le.paciente_id"
        " WHERE le.envio_id = %s ORDER BY le.id"
    )
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute(sql, (*args_r, envio_id))
        filas = cur.fetchall()
    puede_ver_datos = tiene_permiso(sesion, "pacientes_ver_datos")
    permiso_cc = tiene_permiso(sesion, "call_center")
    privilegiado = _es_privilegiado(sesion)
    for f in filas:
        f["es_reservo"] = es_reservo
        centro_cc = f.pop("centro_codigo", None)
        emisor_cc = f.pop("wa_phone_id", None)
        f["emisor_respuesta"] = emisor_cc if puede_ver_datos else None
        f["puede_enviar_callcenter"] = bool(permiso_cc and f.get("paciente_id") and centro_cc)
        if not compacto:
            f["callcenter_ventana_abierta"] = bool(f.get("callcenter_ventana_abierta"))
            f["mensaje_callcenter"] = (_respuesta_sistema("interes", centro_cc)
                                       if f["puede_enviar_callcenter"] else None)
        f["fecha"] = f.pop("fecha_hora").strftime("%d-%m-%Y %H:%M")
        codigo = re.search(r"(?<!\d)(1\d{5})(?!\d)", f.get("descripcion_error") or "")
        f["codigo_error"] = codigo.group(1) if codigo else None
        f["puede_marcar_pendiente"] = bool(
            privilegiado and f.get("paciente_id")
            and f.get("estado_paciente") in ("enviado", "error")
            and (f.get("estado_whatsapp") == "failed" or f.get("estado_envio") == "error"))
        f["interesado"] = bool(f.get("interesado"))
        msg = (f.get("mensaje_respuesta") or "").strip()
        f["mensaje_respuesta"] = msg
        f["respuesta_interes"] = bool(msg) and es_mensaje_interes(msg)
        f["datos_completos"] = puede_ver_datos
        if not f["datos_completos"]:
            f["nombre_paciente"] = _iniciales_paciente(f.get("nombre_paciente"))
            f["numero_telefono"] = _telefono_paciente_oculto(f.get("numero_telefono"))
            f["mensaje_respuesta"] = None
            f["mensaje_enviado"] = None
            f["descripcion_error"] = None
            f["respuesta_interes"] = False
    return filas


class CallCenterManualIn(BaseModel):
    mensaje: str = Field(..., min_length=1, max_length=1000)
    mensaje_preparado: str | None = Field(None, min_length=1, max_length=500)
    mensaje_id: str | None = Field(None, min_length=1, max_length=255)
    categoria: str = Field("general", max_length=30)
    solicitud_id: uuid.UUID | None = None


def _contexto_callcenter_manual_reagendar(envio_id, registro_id):
    with conectar("produccion") as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT r.*, le.wa_phone_id AS emisor_original, le.numero_telefono AS telefono_original,"
            " le.fecha_hora AS fecha_original,"
            " EXISTS (SELECT 1 FROM whatsapp_conversaciones_mensajes cm"
            " WHERE BINARY cm.wa_phone_id=BINARY le.wa_phone_id"
            " AND BINARY cm.telefono_paciente=BINARY le.numero_telefono"
            " AND cm.recibido > DATE_SUB(NOW(), INTERVAL 24 HOUR) AND cm.recibido <= NOW()) AS ventana"
            " FROM paciente_reagendar r JOIN log_envios le ON le.id=r.log_envio_id"
            " JOIN envios e ON e.id=le.envio_id"
            " WHERE e.id=%s AND le.id=%s AND e.base_datos='paciente_reagendar'",
            (envio_id, registro_id),
        )
        cita = cur.fetchone()
    if not cita or cita.get("whatsapp_opt_out"):
        raise HTTPException(409, detail="La cita no está disponible o el paciente se dio de baja.")
    telefono = normalizar_telefono(cita["paciente_telefono_normalizado"] or "")
    if not telefono or telefono != normalizar_telefono(cita["telefono_original"] or ""):
        raise HTTPException(409, detail="El teléfono del paciente cambió desde el envío.")
    if not cita["ventana"]:
        raise HTTPException(409, detail="El paciente debe haber escrito a esta clínica en las últimas 24 horas.")
    cfg = config_all(refresh=True)
    canal = resolver_phone_id(cita["emisor_original"], cfg)
    if (not canal or not canal["configured"]
            or codigo_centro_canonico(canal["codigo"]) != codigo_centro_canonico(cita["centro_codigo"])):
        raise HTTPException(409, detail="La clínica emisora no está disponible.")
    if cfg.get("metodo_envio") != "api_oficial":
        raise HTTPException(409, detail="Activa api_oficial para enviar este mensaje.")
    if cfg.get("entorno") == "desarrollo" and telefono not in _numeros_prueba_editables("desarrollo"):
        raise HTTPException(403, detail="En desarrollo solo puedes enviar a números de prueba.")
    servicio = WhatsAppService(phone_number_id=canal["phoneNumberId"])
    if esta_suprimido(telefono) or servicio._estaba_opt_out(telefono):
        raise HTTPException(409, detail="El paciente está eliminado o dado de baja.")
    numero = re.sub(r"\D", "", cfg.get(f"{canal['codigo']}_CRM_PHONE_NUMBER") or "")
    if not re.fullmatch(r"[1-9]\d{7,14}", numero):
        raise HTTPException(409, detail="Configura el número CRM de la clínica.")
    return cita, canal, telefono, numero


def _preparado_manual_reagendar(cita):
    try:
        return paciente_reagendar.mensaje_preparado_reagendar(cita)
    except ValueError:
        return None


def _enviar_callcenter_manual_reagendar(cita, canal, telefono, numero, texto, preparado):
    if preparado is None:
        raise HTTPException(409, detail="Faltan datos de la cita para preparar el mensaje. Escribe un mensaje personalizado.")
    servicio = WhatsAppService(phone_number_id=canal["phoneNumberId"])
    url = f"https://wa.me/{numero}?text={urllib.parse.quote(preparado, safe='')}"
    ok, respuesta_id, error, _ = asyncio.run(servicio.enviar(
        telefono, texto, plantilla={"cta": {"texto": "Ir a call center", "url": url}}))
    registrar_historial(None, cita.get("paciente_nombre") or "", telefono, "reagendar_respuesta",
                        texto, "enviado" if ok else "error", error, ambiente="produccion",
                        whatsapp_message_id=respuesta_id, tabla_pacientes="paciente_reagendar", emisor=canal,
                        guardar_emisor_sin_id=True)
    if not ok:
        raise HTTPException(502, detail="Meta no aceptó el mensaje de reagendamiento.")
    return respuesta_id


def _registro_callcenter_manual(envio_id, registro_id, ambiente, sesion):
    if not tiene_permiso(sesion, "call_center"):
        raise HTTPException(403, detail="No tienes permiso para enviar el botón de call center.")
    # Reutiliza la autorización por envío y área del historial.
    detalle = detalle_historial(str(envio_id), ambiente=ambiente, sesion=sesion)
    fila = next((f for f in detalle if f["id"] == registro_id), None)
    if fila is None:
        raise HTTPException(404, detail="Registro no encontrado en este envío.")
    return fila


def _contexto_callcenter_manual(envio_id, registro_id, ambiente):
    with conectar(ambiente) as conn, conn.cursor() as cur:
        cur.execute("SELECT l.paciente_id, l.numero_telefono, l.wa_phone_id, l.whatsapp_message_id,"
                    " COALESCE(l.tabla_pacientes, e.tabla_pacientes, e.base_datos) AS tabla,"
                    " e.reservo_lista_id"
                    " FROM log_envios l JOIN envios e ON e.id=l.envio_id"
                    " WHERE l.id=%s AND l.envio_id=%s", (registro_id, envio_id))
        origen = cur.fetchone()
        if not origen or not origen["paciente_id"]:
            raise HTTPException(409, detail="El paciente de este registro no está disponible.")
        tabla = origen["tabla"]
        if tabla in ("produccion", "desarrollo", nombre_base(ambiente)):
            tabla = tabla_pacientes(ambiente)
        if tabla == reservo_pacientes.TABLA_LISTA_RESERVO:
            lista_id = origen.get("reservo_lista_id")
            if not lista_id:
                raise HTTPException(409, detail="No se pudo identificar la lista Reservo de este envío.")
            cur.execute(f"SELECT * FROM {tabla} WHERE id=%s AND lista_id=%s",
                        (origen["paciente_id"], lista_id))
        else:
            if not servicio_areas.tabla_valida(tabla) or not servicio_areas.tabla_fisica_existe(tabla):
                raise HTTPException(409, detail="La base de este paciente no está disponible.")
            cur.execute(f"SELECT * FROM {tabla} WHERE id=%s", (origen["paciente_id"],))
        paciente = cur.fetchone()
        if not paciente or paciente.get("whatsapp_opt_out"):
            raise HTTPException(409, detail="El paciente no está disponible o se dio de baja.")
        emisor = resolver_phone_id(origen["wa_phone_id"])
        if not emisor or not emisor.get("configured"):
            raise HTTPException(409, detail="La clínica emisora no está disponible.")
        telefono = normalizar_telefono(paciente.get("telefono"))
        if not telefono or telefono != normalizar_telefono(origen["numero_telefono"]):
            raise HTTPException(409, detail="El teléfono del paciente cambió desde este envío.")
        cur.execute("SELECT 1 FROM whatsapp_conversaciones_mensajes"
                    " WHERE wa_phone_id=%s AND telefono_paciente=%s"
                    " AND recibido > DATE_SUB(NOW(), INTERVAL 24 HOUR)"
                    " AND recibido <= NOW() LIMIT 1",
                    (emisor["phoneNumberId"], telefono))
        if not cur.fetchone():
            raise HTTPException(409, detail="El paciente debe haber escrito a esta clínica en las últimas 24 horas.")
    if config_get("metodo_envio") != "api_oficial":
        raise HTTPException(409, detail="Activa api_oficial para enviar este mensaje.")
    if config_get("entorno") == "desarrollo" and telefono not in _numeros_prueba_editables("desarrollo"):
        raise HTTPException(403, detail="En desarrollo solo puedes enviar a números de prueba.")
    if esta_suprimido(telefono) or WhatsAppService()._estaba_opt_out(telefono):
        raise HTTPException(409, detail="El paciente está eliminado o dado de baja.")
    return paciente, emisor, tabla, origen.get("whatsapp_message_id")


def _entrada_respuesta_manual(mensaje_id, telefono, emisor, ambiente, *, paciente_id=None, tabla=None,
                              desde=None):
    wa_id = emisor["phoneNumberId"]
    tabla_comun = tabla and tabla != reservo_pacientes.TABLA_LISTA_RESERVO
    condicion, args_tabla = _cond_tabla_log(tabla) if tabla_comun else ("", ())
    with conectar(ambiente) as conn, conn.cursor() as cur:
        if mensaje_id.isascii() and mensaje_id.isdecimal() and desde is None:
            if len(mensaje_id) > 18:
                raise HTTPException(404, detail="Mensaje entrante no encontrado.")
            cur.execute(
                "SELECT mensaje AS texto FROM log_envios WHERE id=%s AND plantilla_clave='respuesta'"
                " AND BINARY wa_phone_id=BINARY %s AND numero_telefono=%s"
                + (" AND paciente_id=%s" if tabla_comun else "") + f" {condicion}",
                (int(mensaje_id), wa_id, telefono, *((paciente_id,) if tabla_comun else ()), *args_tabla),
            )
        else:
            sql = ("SELECT cm.texto, cm.tipo, cm.audio_transcripcion FROM whatsapp_conversaciones_mensajes cm"
                   " WHERE BINARY cm.mensaje_id=BINARY %s AND BINARY cm.wa_phone_id=BINARY %s"
                   " AND cm.telefono_paciente=%s")
            args = (mensaje_id, wa_id, telefono)
            if desde is not None:
                sql += " AND cm.recibido >= %s"
                args += (desde,)
            elif tabla_comun:
                sql += (" AND EXISTS (SELECT 1 FROM log_envios WHERE plantilla_clave='respuesta'"
                        " AND BINARY whatsapp_message_id=BINARY cm.mensaje_id"
                        " AND BINARY wa_phone_id=BINARY cm.wa_phone_id"
                        f" AND paciente_id=%s {condicion})")
                args += (paciente_id, *args_tabla)
            cur.execute(sql, args)
        entrada = cur.fetchone()
    if not entrada:
        raise HTTPException(404, detail="Mensaje entrante no encontrado en esta conversación y clínica.")
    return respuestas_manuales.contexto_original(
        entrada.get("texto"), entrada.get("tipo"), entrada.get("audio_transcripcion"))


def _vista_respuesta_manual(envio_id, registro_id, mensaje_id, categoria, ambiente, sesion):
    if not tiene_permiso(sesion, "pacientes_ver_datos"):
        raise HTTPException(403, detail="No tienes permiso para responder desde esta conversación.")
    fila = _registro_callcenter_manual(envio_id, registro_id, ambiente, sesion)
    reagendar = bool(fila.get("reagendamiento"))
    cierre = ""
    if categoria not in ("general", "interes", *respuestas_manuales.CATEGORIAS) and not (
        reagendar and categoria == "reagendamiento"
    ):
        raise HTTPException(422, detail="Elige una categoría disponible para esta respuesta.")
    if reagendar:
        envio_id = reagendar_batches.resolver_envio(envio_id)
        cita, emisor, telefono, numero = _contexto_callcenter_manual_reagendar(envio_id, registro_id)
        original = _entrada_respuesta_manual(mensaje_id, telefono, emisor, "produccion",
                                            desde=cita["fecha_original"])
        paciente = {"nombre": cita.get("paciente_nombre") or "", "telefono": telefono}
        referencia = None
        destino = (cita, emisor, telefono, numero)
    else:
        paciente, emisor, tabla, referencia = _contexto_callcenter_manual(envio_id, registro_id, ambiente)
        telefono = normalizar_telefono(paciente["telefono"])
        original = _entrada_respuesta_manual(mensaje_id, telefono, emisor, ambiente,
                                            paciente_id=paciente["id"], tabla=tabla)
        numero = re.sub(r"\D", "", config_get(f"{emisor['codigo']}_CRM_PHONE_NUMBER") or "")
        if not re.fullmatch(r"[1-9]\d{7,14}", numero):
            raise HTTPException(409, detail="Configura el número CRM de la clínica.")
        destino = (paciente, emisor, tabla)
    codigo = emisor["codigo"]
    if categoria == "reagendamiento":
        preparado = _preparado_manual_reagendar(cita) or "Hola, quisiera continuar con mi reagendamiento."
        texto = _respuesta_sistema("reagendar_derivacion", codigo)
    elif categoria == "general":
        texto = _respuesta_sistema("consulta_callcenter", codigo)
        formato = config_get(_clave_respuesta_sistema(codigo, "preparado_consulta")) or ""
        introduccion = ""
        if formato.count("{consulta}") == 1:
            introduccion, _, cierre = formato.partition("{consulta}")
            cierre = cierre.strip()
        introduccion = introduccion.strip() or "Hola, quisiera comunicarme con el call center de {clinica}."
    elif categoria == "interes":
        texto = _respuesta_sistema("interes", codigo)
        introduccion = _mensaje_preparado_callcenter(paciente, emisor, referencia=referencia)
    else:
        texto = _respuesta_sistema(f"manual_{categoria}", codigo)
        introduccion = _respuesta_sistema(f"preparado_{categoria}", codigo)
    if categoria != "reagendamiento":
        texto = renderizar_mensaje(texto, paciente)
        preparado = introduccion.replace("{clinica}", emisor["nombre"])
    return {"clinica": emisor["nombre"], "numero_call_center": numero, "consulta": original,
            "mensaje": texto, "mensaje_preparado": preparado, "cierre": cierre,
            "reagendamiento": reagendar, "incluir_mensaje_original": categoria != "interes"}, destino


def _reservar_respuesta_manual(solicitud_id, registro_id, mensaje_id, categoria, centro, actor):
    clave = str(solicitud_id)
    alcance = (registro_id, mensaje_id, categoria, centro, actor)
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO respuestas_manuales_envios"
            " (solicitud_id, registro_id, mensaje_entrante, categoria, centro_codigo, actor)"
            " VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE solicitud_id=solicitud_id",
            (clave, *alcance),
        )
        nuevo = cur.rowcount == 1
        cur.execute("SELECT registro_id, mensaje_entrante, categoria, centro_codigo, actor, estado"
                    " FROM respuestas_manuales_envios WHERE solicitud_id=%s", (clave,))
        fila = cur.fetchone()
        conn.commit()
    if tuple(fila[k] for k in ("registro_id", "mensaje_entrante", "categoria", "centro_codigo", "actor")) != alcance:
        raise HTTPException(409, detail="Esta confirmación pertenece a otra respuesta.")
    if not nuevo and fila["estado"] != "aceptado":
        raise HTTPException(409, detail="Esta confirmación ya fue procesada o sigue en curso. Revisa el historial.")
    return nuevo


def _terminar_respuesta_manual(solicitud_id, estado, message_id=None):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("UPDATE respuestas_manuales_envios SET estado=%s, mensaje_meta=%s"
                    " WHERE solicitud_id=%s", (estado, message_id, str(solicitud_id)))
        conn.commit()


def previsualizar_callcenter_manual(envio_id: int, registro_id: int, ambiente: str = Query("produccion"),
                                   sesion: dict = Depends(exigir("historial")), *,
                                   mensaje_id: str = Query("", max_length=255),
                                   categoria: str = Query("general", max_length=30)):
    if isinstance(mensaje_id, str) and mensaje_id:
        vista, _ = _vista_respuesta_manual(envio_id, registro_id, mensaje_id, categoria, ambiente, sesion)
        categorias = [
            {"codigo": "interes", "grupo": "Interés", "etiqueta": "Enviar botón de call center"},
        ] + [
            {"codigo": codigo, "grupo": respuesta.grupo, "etiqueta": respuesta.etiqueta}
            for codigo, respuesta in respuestas_manuales.CATEGORIAS.items()
        ]
        if vista["reagendamiento"]:
            categorias.insert(0, {"codigo": "reagendamiento", "grupo": "Reagendamiento",
                                 "etiqueta": "Continuar con el reagendamiento"})
        return {**vista, "categorias": categorias, "solicitud_id": str(uuid.uuid4())}
    fila = _registro_callcenter_manual(envio_id, registro_id, ambiente, sesion)
    if fila.get("reagendamiento"):
        cita, _, _, _ = _contexto_callcenter_manual_reagendar(envio_id, registro_id)
        preparado = _preparado_manual_reagendar(cita)
    else:
        paciente, emisor, _, referencia = _contexto_callcenter_manual(envio_id, registro_id, ambiente)
        preparado = _mensaje_preparado_callcenter(paciente, emisor, referencia=referencia)
    return {"mensaje_preparado": preparado}


def enviar_callcenter_manual(envio_id: int, registro_id: int, body: CallCenterManualIn,
                            ambiente: str = Query("produccion"),
                            sesion: dict = Depends(exigir("historial"))):
    if body.mensaje_id is not None:
        return _enviar_respuesta_contextual(envio_id, registro_id, body, ambiente, sesion)
    fila = _registro_callcenter_manual(envio_id, registro_id, ambiente, sesion)
    texto = body.mensaje.strip()
    if not texto:
        raise HTTPException(422, detail="Escribe el mensaje que acompañará al botón.")
    preparado = body.mensaje_preparado
    if preparado is not None:
        preparado = preparado.strip()
        if not preparado:
            raise HTTPException(422, detail="Escribe el mensaje preparado o usa el predeterminado.")
    if fila.get("reagendamiento"):
        cita, canal, telefono, numero = _contexto_callcenter_manual_reagendar(envio_id, registro_id)
        _enviar_callcenter_manual_reagendar(
            cita, canal, telefono, numero, texto, preparado or _preparado_manual_reagendar(cita))
        try:
            auditoria_registrar(sesion.get("usuario", ""), "callcenter_manual", str(registro_id),
                               "Envió manualmente un botón de reagendamiento al CRM de la clínica")
        except Exception as exc:
            log_error("auditar envío manual de reagendamiento", exc, solo_tipo=True)
        return {"ok": True, "mensaje": "Meta aceptó el mensaje con el botón de reagendamiento."}
    paciente, emisor, tabla, referencia = _contexto_callcenter_manual(envio_id, registro_id, ambiente)
    resultado = _despachar_call_center(paciente, ambiente, tabla=tabla,
                                      texto_personalizado=texto, emisor_forzado=emisor,
                                      automatico=False, referencia=referencia, mensaje_preparado=preparado)
    if not resultado["ok"]:
        raise HTTPException(502, detail=resultado.get("error") or "Meta no aceptó el mensaje.")
    try:
        auditoria_registrar(sesion.get("usuario", ""), "callcenter_manual", str(registro_id),
                           "Envió manualmente un mensaje con botón al CRM de la clínica")
    except Exception as exc:
        log_error("auditar envío manual de call center", exc, solo_tipo=True)
    return {"ok": True, "mensaje": "Meta aceptó el mensaje con el botón de call center."}


def _enviar_respuesta_contextual(envio_id, registro_id, body, ambiente, sesion):
    texto = body.mensaje.strip()
    if not body.solicitud_id or not texto or (body.mensaje_preparado is not None and not body.mensaje_preparado.strip()):
        raise HTTPException(422, detail="Completa el mensaje y confirma el envío.")
    vista, destino = _vista_respuesta_manual(
        envio_id, registro_id, body.mensaje_id, body.categoria, ambiente, sesion)
    preparado = (body.mensaje_preparado or vista["mensaje_preparado"]).strip()
    if vista["incluir_mensaje_original"]:
        preparado = respuestas_manuales.preparar_texto(preparado, vista["consulta"], vista["cierre"])
    if not respuestas_manuales.cabe_en_enlace(vista["numero_call_center"], preparado):
        raise HTTPException(422, detail="El texto supera el tamaño del enlace. Acorta la introducción o pide una consulta más breve.")
    emisor = destino[1]
    confirmacion = {"ok": True, "mensaje": "Meta aceptó el mensaje con el botón de call center."}
    if not _reservar_respuesta_manual(body.solicitud_id, registro_id, body.mensaje_id, body.categoria,
                                      emisor["codigo"], sesion.get("usuario", "")):
        return confirmacion
    try:
        if vista["reagendamiento"]:
            meta_id = _enviar_callcenter_manual_reagendar(*destino, texto, preparado)
        else:
            paciente, emisor, tabla = destino
            resultado = _despachar_call_center(paciente, ambiente, tabla=tabla, texto_personalizado=texto,
                                              emisor_forzado=emisor, automatico=False, mensaje_preparado=preparado,
                                              propagar_incierto=True)
            if not resultado["ok"]:
                raise HTTPException(502, detail="Meta no confirmó la aceptación de esta respuesta.")
            meta_id = resultado.get("message_id")
    except HTTPException:
        _terminar_respuesta_manual(body.solicitud_id, "error")
        raise
    except Exception as exc:
        log_error("respuesta manual: aceptación no confirmada", exc, solo_tipo=True)
        _terminar_respuesta_manual(body.solicitud_id, "incierto")
        raise HTTPException(502, detail="No se pudo confirmar el envío. Revisa el historial antes de volver a enviar.") from exc
    _terminar_respuesta_manual(body.solicitud_id, "aceptado", meta_id)
    try:
        auditoria_registrar(sesion.get("usuario", ""), "callcenter_manual", str(registro_id),
                           f"{emisor['codigo']} · {body.categoria} · {body.solicitud_id}")
    except Exception as exc:
        log_error("auditar respuesta manual", exc, solo_tipo=True)
    return confirmacion


class FallidosPendientesIn(BaseModel):
    registros: list[int]


def marcar_fallidos_pendientes(envio_id: int, body: FallidosPendientesIn,
                              sesion: dict = Depends(exigir("historial"))):
    """Rehabilita manualmente fallos confirmados; nunca reenvía mensajes."""
    if not _es_privilegiado(sesion):
        raise HTTPException(403, detail="Solo administradores y desarrolladores pueden hacer este cambio.")
    ids = list(dict.fromkeys(body.registros))
    if not ids or len(ids) > 500 or any(i <= 0 for i in ids):
        raise HTTPException(422, detail="Selecciona entre 1 y 500 mensajes con error.")
    marcadores = ", ".join("%s" for _ in ids)
    actualizados = omitidos = 0
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, base_datos, tabla_pacientes, reservo_lista_id"
                    " FROM envios WHERE id = %s", (envio_id,))
        envio = cur.fetchone()
        if not envio:
            raise HTTPException(404, detail="Envío no encontrado.")
        tabla = envio.get("tabla_pacientes") or envio.get("base_datos")
        es_lista_reservo = (tabla == reservo_pacientes.TABLA_LISTA_RESERVO
                            and envio.get("reservo_lista_id"))
        if es_lista_reservo:
            cur.execute("SELECT id FROM reservo_bases_contacto WHERE id=%s",
                        (envio["reservo_lista_id"],))
            if not cur.fetchone():
                raise HTTPException(409, detail="La base de Reservo de este envío ya no está disponible.")
        elif not servicio_areas.tabla_valida(tabla) or not servicio_areas.tabla_fisica_existe(tabla):
            raise HTTPException(409, detail="La base de pacientes de este envío no está disponible.")
        if not columna_existe(tabla, "estado") or not columna_existe(tabla, "whatsapp_opt_out"):
            raise HTTPException(409, detail="Esta base no permite cambiar el estado de los pacientes.")
        filtro_lista = (" AND EXISTS (SELECT 1 FROM reservo_lista_pacientes rp"
                        " WHERE rp.id = log_envios.paciente_id AND rp.lista_id = %s)"
                        if es_lista_reservo else "")
        cur.execute(
            "SELECT id, paciente_id, numero_telefono, estado_envio, estado_whatsapp, tabla_pacientes"
            f" FROM log_envios WHERE envio_id = %s AND id IN ({marcadores}){filtro_lista} ORDER BY id FOR UPDATE",
            ((envio_id, *ids, envio["reservo_lista_id"]) if es_lista_reservo else (envio_id, *ids)),
        )
        registros = cur.fetchall() or []
        if len(registros) != len(ids):
            raise HTTPException(422, detail="La selección contiene mensajes de otro envío.")
        for r in registros:
            if (r.get("tabla_pacientes") not in (None, tabla) or not r.get("paciente_id")
                    or not (r.get("estado_whatsapp") == "failed"
                    or r.get("estado_envio") == "error")):
                omitidos += 1
                continue
            # Solo el último intento de campaña puede volver a habilitar al
            # paciente; una entrega posterior no debe quedar sobrescrita.
            cur.execute(
                "SELECT MAX(l.id) AS ultimo FROM log_envios l"
                " LEFT JOIN envios e ON e.id = l.envio_id"
                " WHERE l.paciente_id = %s"
                " AND COALESCE(l.tabla_pacientes, e.tabla_pacientes, e.base_datos) = %s"
                " AND l.plantilla_clave NOT IN ('respuesta','ajuste_manual')",
                (r["paciente_id"], tabla),
            )
            if (cur.fetchone() or {}).get("ultimo") != r["id"]:
                omitidos += 1
                continue
            filtro_lista_paciente = " AND lista_id = %s" if es_lista_reservo else ""
            args_paciente = ((r["paciente_id"], envio["reservo_lista_id"])
                             if es_lista_reservo else (r["paciente_id"],))
            cur.execute(
                f"SELECT telefono, estado, whatsapp_opt_out FROM {tabla}"
                f" WHERE id = %s{filtro_lista_paciente} FOR UPDATE", args_paciente)
            paciente = cur.fetchone()
            if not paciente or paciente.get("whatsapp_opt_out") or paciente.get("estado") == "pendiente" \
                    or normalizar_telefono(paciente.get("telefono") or "") != normalizar_telefono(r.get("numero_telefono") or "") \
                    or esta_suprimido(paciente["telefono"]):
                omitidos += 1
                continue
            cur.execute(
                f"UPDATE {tabla} SET estado = 'pendiente' WHERE id = %s{filtro_lista_paciente}",
                args_paciente)
            actualizados += 1
        conn.commit()
    if actualizados:
        auditoria_registrar(sesion.get("usuario", ""), "fallidos_marcados_pendientes",
                            f"envios:{envio_id}", f"{actualizados} pacientes; {omitidos} omitidos")
    return {"ok": True, "actualizados": actualizados, "omitidos": omitidos}


def actualizar_respuesta(registro_id: int, body: EstadoPacienteIn,
                         ambiente: str = Query("produccion"),
                         sesion: dict = Depends(exigir("historial"))):
    if body.estado not in ("pendiente", "respondio", "baja"):
        raise HTTPException(400, detail="Respuesta inválida. Use: pendiente, respondio, baja")
    cols_log = columnas_tabla("log_envios", ambiente)
    cols_env = columnas_tabla("envios", ambiente)
    with conectar(ambiente) as conn, conn.cursor() as cur:
        if "envio_id" in cols_log:
            area_expr = "e.area_id" if "area_id" in cols_env else "NULL"
            base_expr = "e.base_datos" if "base_datos" in cols_env else "NULL"
            tabla_expr = "le.tabla_pacientes" if "tabla_pacientes" in cols_log else "NULL"
            cur.execute(
                f"SELECT le.numero_telefono, {area_expr} AS area_id,"
                f" {base_expr} AS base_datos, {tabla_expr} AS tabla_pacientes"
                " FROM log_envios le LEFT JOIN envios e ON e.id = le.envio_id"
                " WHERE le.id = %s",
                (registro_id,),
            )
        else:
            tabla_expr = "tabla_pacientes" if "tabla_pacientes" in cols_log else "NULL"
            cur.execute(f"SELECT numero_telefono, NULL AS area_id, NULL AS base_datos,"
                        f" {tabla_expr} AS tabla_pacientes"
                        " FROM log_envios WHERE id = %s", (registro_id,))
        registro = cur.fetchone()
        if not registro:
            raise HTTPException(404, detail="Registro no encontrado")
        esp_id_reg = registro.get("area_id")
        if esp_id_reg is not None:
            if servicio_areas.obtener_area(esp_id_reg) is not None:
                _exigir_area(sesion, esp_id_reg)
            elif not _es_privilegiado(sesion):
                raise HTTPException(403, detail="No tienes acceso a este registro.")
        elif not _es_privilegiado(sesion):
            raise HTTPException(403, detail="No tienes acceso a este registro.")
        base_registro = registro.get("tabla_pacientes") or registro.get("base_datos") or ""
        if base_registro:
            entorno_registro = "desarrollo" if base_registro == "pacientes_dev" else "produccion"
            permitidos = _numeros_prueba_editables(entorno_registro)
        else:
            # Logs antiguos sin base identificable: nunca admitir números que
            # no sean de prueba, sin confiar en el `ambiente` del cliente.
            permitidos = (_numeros_prueba_editables("desarrollo") |
                          _numeros_prueba_editables("produccion"))
        _exigir_numero_prueba_editable(
            registro.get("numero_telefono"), permitidos)
        cur.execute("UPDATE log_envios SET respuesta = %s WHERE id = %s", (body.estado, registro_id))
        conn.commit()
    return {"ok": True}


def _pacientes_por_respuesta(ambiente: str, tabla: str | None = None,
                             centro_codigo: str | None = None) -> dict:
    """Cuántos pacientes hay en cada estado de respuesta de WhatsApp
    (pendiente / respondió / baja), usando la señal 'pegajosa'.

    Solo se cuentan los pacientes a los que YA se les envió un mensaje
    (estado = 'enviado'); los pendientes y los que fallaron quedan fuera.
    Con `tabla` cuenta una area en vez de la del entorno."""
    t = tabla or tabla_pacientes(ambiente)
    tiene_opt = columna_existe(t, "whatsapp_opt_out", ambiente)
    log_tiene_tabla = "tabla_pacientes" in columnas_tabla("log_envios", ambiente)
    re_expr = expr_respuesta_efectiva("p", tiene_opt, columna_existe(t, "respuesta_manual", ambiente),
                                      tabla_log=t if ((tabla or ambiente == "desarrollo") and log_tiene_tabla) else None,
                                      tiene_interes=columna_existe(t, "interesado", ambiente)
                                      and columna_existe(t, "no_interesado", ambiente))
    where = " WHERE p.estado = 'enviado'" if columna_existe(t, "estado", ambiente) else ""
    parametros = ()
    if centro_codigo:
        condicion = "l.tabla_pacientes = %s" if tabla else "l.tabla_pacientes IS NULL"
        where += (" AND " if where else " WHERE ") + (
            "EXISTS (SELECT 1 FROM log_envios l WHERE l.paciente_id = p.id"
            " AND l.centro_codigo = %s AND l.estado_envio = 'enviado'"
            f" AND {condicion})")
        parametros = (centro_codigo, t) if tabla else (centro_codigo,)
    base = {"pendiente": 0, "respondio": 0, "baja": 0}
    try:
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {re_expr} AS r, COUNT(*) AS n FROM {t} p{where} GROUP BY r",
                        parametros or None)
            for row in cur.fetchall():
                if row["r"] in base:
                    base[row["r"]] = int(row["n"] or 0)
    except Exception as e:
        log_error(f"_pacientes_por_respuesta({ambiente})", e)
    base["total"] = sum(base.values())
    return base


def _pacientes_por_interes(ambiente: str, tabla: str | None = None,
                           centro_codigo: str | None = None) -> dict:
    """Interés explícito de pacientes con un envío realizado; quienes no han
    expresado interés ni rechazo quedan sin clasificar, no como no interesados."""
    t = tabla or tabla_pacientes(ambiente)
    columnas = columnas_tabla(t, ambiente)
    interesado = "COALESCE(p.interesado, 0)" if "interesado" in columnas else "0"
    no_interesado = "COALESCE(p.no_interesado, 0)" if "no_interesado" in columnas else "0"
    estado = (
        f"CASE WHEN {interesado} = 1 THEN 'interesado' "
        f"WHEN {no_interesado} = 1 THEN 'no_interesado' "
        "ELSE 'sin_clasificar' END"
    )
    where = " WHERE p.estado = 'enviado'" if "estado" in columnas else ""
    parametros = ()
    if centro_codigo:
        condicion = "l.tabla_pacientes = %s" if tabla else "l.tabla_pacientes IS NULL"
        where += (" AND " if where else " WHERE ") + (
            "EXISTS (SELECT 1 FROM log_envios l WHERE l.paciente_id = p.id"
            " AND l.centro_codigo = %s AND l.estado_envio = 'enviado'"
            f" AND {condicion})")
        parametros = (centro_codigo, t) if tabla else (centro_codigo,)
    base = {"interesado": 0, "no_interesado": 0, "sin_clasificar": 0}
    try:
        with conectar(ambiente) as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {estado} AS categoria, COUNT(*) AS n FROM {t} p{where} GROUP BY categoria",
                        parametros or None)
            for row in cur.fetchall():
                if row["categoria"] in base:
                    base[row["categoria"]] = int(row["n"] or 0)
    except Exception as e:
        log_error(f"_pacientes_por_interes({ambiente})", e)
    base["total"] = sum(base.values())
    return base


# Las áreas usan tablas pacientes_<slug> en producción. Desarrollo se consulta
# por separado para no mezclar datos de prueba con métricas de producción.
_SOLO_PROD = (
    "envio_id IN (SELECT id FROM envios WHERE base_datos <> 'pacientes_dev'"
    " AND (base_datos = 'pacientes_prod' OR area_id IS NOT NULL OR reservo_lista_id IS NOT NULL))"
)
_SOLO_DEV = (
    "envio_id IN (SELECT id FROM envios WHERE base_datos = 'pacientes_dev'"
    " AND area_id IS NULL)"
)

# Respuestas automáticas del sistema (texto libre, ventana de 24 h): no son
# parte de un lote (envio_id NULL) y siempre cuentan como servicio.
_CLAVES_RESPUESTA_AUTO = ("call_center", "baja_aviso", "retractacion_aviso",
                          "lista_opciones", "lista_respuesta", "consulta_aclaracion",
                          "insulto_aviso", "reagendar_respuesta")
# En costos entran aunque no tengan lote: si salieron por api_oficial, Meta
# las cobró de verdad (las simuladas se excluyen por no tener message_id).
_SOLO_PROD_O_AUTO = (
    f"({_SOLO_PROD} OR (envio_id IS NULL AND plantilla_clave IN"
    f" ({', '.join(repr(c) for c in _CLAVES_RESPUESTA_AUTO)})"
    " AND COALESCE(tabla_pacientes, '') <> 'pacientes_dev'))"
)
_SOLO_DEV_O_AUTO = (
    f"({_SOLO_DEV} OR (envio_id IS NULL AND plantilla_clave IN"
    f" ({', '.join(repr(c) for c in _CLAVES_RESPUESTA_AUTO)})"
    " AND tabla_pacientes = 'pacientes_dev'))"
)


def _filtro_esp_estadisticas(sesion: dict, area_id: int | None) -> tuple[str, tuple, dict | None]:
    """Filtro SQL por area para estadísticas (solo admin/dev).
    Devuelve (fragmento AND, params, area|None)."""
    if area_id is None:
        return "", (), None
    esp = _exigir_area(sesion, area_id)
    # Algunos lotes pendientes de confirmación antiguos se crearon sin area_id
    # en envios, pero cada fila de log_envios sí conserva el área real.
    return (" AND (area_id = %s OR (area_id IS NULL AND"
            " envio_id IN (SELECT id FROM envios WHERE area_id = %s)))",
            (esp["id"], esp["id"]), esp)


def _alcance_estadisticas(sesion: dict, area_id: int | None, base: str):
    """Separa desarrollo de producción en los tres paneles estadísticos."""
    if base not in ("produccion", "desarrollo"):
        raise HTTPException(400, detail="base debe ser produccion o desarrollo")
    if base == "desarrollo":
        if area_id is not None:
            raise HTTPException(400, detail="Desarrollo no se combina con un área")
        return _SOLO_DEV, _SOLO_DEV_O_AUTO, "", (), None
    filtro_esp, args_esp, esp = _filtro_esp_estadisticas(sesion, area_id)
    return _SOLO_PROD, _SOLO_PROD_O_AUTO, filtro_esp, args_esp, esp


def listar_envios_estadisticas(base: str = "produccion", area_id: int | None = Query(None),
                              centro: str = "todos", pagina: int = Query(1, ge=1),
                              tipo: str = "todos",
                              q: str = Query("", max_length=100),
                              limite: int = 25,
                              sesion: dict = Depends(solo_admin)):
    if not 1 <= limite <= 100:
        raise HTTPException(422, detail="La cantidad por página debe estar entre 1 y 100.")
    _alcance_estadisticas(sesion, area_id, base)
    if centro != "todos" and centro not in catalogo_centros(incluir_inactivas=True):
        raise HTTPException(422, detail="Centro emisor inválido.")
    condiciones = ["e.base_datos='pacientes_dev'" if base == "desarrollo"
                   else "COALESCE(e.base_datos,'')<>'pacientes_dev'",
                   "NOT EXISTS (SELECT 1 FROM reagendar_envios_agrupados a WHERE a.envio_id=e.id)"]
    args = []
    if tipo not in ("todos", "manual", "programado", "reagendamiento", "simulado"):
        raise HTTPException(422, detail="Tipo de envío inválido.")
    if tipo == "simulado":
        condiciones.append("e.base_datos='simulacion'")
    elif tipo == "reagendamiento":
        condiciones.append("e.base_datos='paciente_reagendar'")
    elif tipo in ("manual", "programado"):
        condiciones.append("COALESCE(e.base_datos,'') NOT IN ('paciente_reagendar','simulacion')")
        condiciones.append("e.programado_id IS NULL" if tipo == "manual" else "e.programado_id IS NOT NULL")
    if area_id is not None:
        condiciones.append("(e.area_id=%s OR (e.area_id IS NULL AND EXISTS"
                           " (SELECT 1 FROM log_envios l WHERE l.envio_id=e.id AND l.area_id=%s)))")
        args.extend((area_id, area_id))
    if centro != "todos":
        condiciones.append("e.centro_codigo=%s")
        args.append(centro)
    if q.strip():
        condiciones.append("(e.plantilla_nombre LIKE %s OR CAST(e.id AS CHAR)=%s)")
        args.extend((f"%{q.strip()}%", q.strip()))
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM envios e WHERE " + " AND ".join(condiciones), tuple(args))
        total = int((cur.fetchone() or {}).get("n") or 0)
        paginas = max(1, math.ceil(total / limite))
        pagina = min(pagina, paginas)
        cur.execute("SELECT e.id, e.plantilla_nombre, e.fecha_hora, e.centro_codigo, e.base_datos, e.programado_id,"
                    " e.total_pacientes FROM envios e WHERE " + " AND ".join(condiciones)
                    + " ORDER BY e.fecha_hora DESC, e.id DESC LIMIT %s OFFSET %s",
                    (*args, limite + 1, (pagina - 1) * limite))
        filas = cur.fetchall()
    centros = catalogo_centros(incluir_inactivas=True)
    return {"items": [{**f, "fecha": f["fecha_hora"].strftime("%d-%m-%Y %H:%M") if f.get("fecha_hora") else "—",
                        "tipo": "simulado" if f.get("base_datos") == "simulacion" else
                                "reagendamiento" if f.get("base_datos") == "paciente_reagendar" else
                                "programado" if f.get("programado_id") else "manual",
                        "centro": "Clínica simulada" if f.get("base_datos") == "simulacion" else centros.get(f.get("centro_codigo"), "Emisor histórico")}
                       for f in filas[:limite]], "hay_mas": pagina < paginas, "pagina": pagina,
            "paginas": paginas, "total": total, "limite": limite}


def obtener_estadisticas_envio(envio_id: int, sesion: dict = Depends(solo_admin)):
    envio_id = reagendar_batches.resolver_envio(envio_id)
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT e.id, e.plantilla_clave, e.plantilla_nombre, e.total_pacientes,"
                    " e.centro_codigo, e.numero_emisor, e.fecha_hora, e.base_datos,"
                    " (SELECT MIN(l.fecha_hora) FROM log_envios l WHERE l.envio_id=e.id) AS inicio_envio"
                    " FROM envios e WHERE e.id=%s", (envio_id,))
        envio = cur.fetchone()
        if not envio:
            raise HTTPException(404, detail="Envío no encontrado.")
        if envio.get("base_datos") == "simulacion":
            datos = simulacion_envio.obtener(envio_id)
            if not datos:
                raise HTTPException(404, detail="Simulación no encontrada.")
            return datos
        datos = estadisticas_envio.resumen(cur, envio)
    plantilla = next((p for p in leer_plantillas() if p.get("clave") == envio.get("plantilla_clave")
                      and p.get("centro_codigo") == envio.get("centro_codigo")), {})
    acciones = {str(b.get("texto") or "").strip().casefold(): b.get("accion")
                for b in plantilla.get("botones") or []}

    def accion(fila):
        valor = fila.get("accion") or acciones.get(str(fila.get("boton") or "").strip().casefold())
        if valor == "reagendar":
            return "interes"
        if valor:
            return valor
        texto = fila.get("boton") or ""
        if WhatsAppService._es_baja(texto):
            return "baja"
        if whatsapp_service.es_mensaje_no_interes(texto):
            return "desinteres"
        return "interes" if es_mensaje_interes(texto) else "sin_clasificar"

    estadisticas_envio.clasificar_decisiones(datos, accion)
    for boton in plantilla.get("botones") or []:
        if not any(str(f.get("boton") or "").strip().casefold() == str(boton.get("texto") or "").strip().casefold()
                   for f in datos["botones"]):
            datos["botones"].append({"boton": boton.get("texto"), "accion": boton.get("accion"),
                "clics": 0, "pacientes": 0, "porcentaje": 0,
                "medible": boton.get("tipo") not in ("url", "telefono")})
    moneda = _moneda_cuenta()
    tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
    categorias = _categorias_por_clave()
    coste, mensajes_coste, incompleto = 0.0, 0, False
    moneda_coste = None
    segmentos = []
    datos.pop("entregas_coste")
    for celda in datos["segmentos"]:
        if not celda["validos"]:
            continue
        importe = 0.0
        mensajes = int(celda["pacientes"])
        mensajes_coste += mensajes
        if mensajes:
            if celda.get("precio_unitario") is not None:
                unitario = float(celda["precio_unitario"])
                moneda_fila = celda.get("precio_moneda")
            else:
                cat = celda.get("precio_categoria") or categorias.get(celda["clave"])
                tarifa = _tarifa_para_fecha(tarifas, str(celda["fecha"]))
                unitario = (tarifa or {}).get(cat) if cat in _CATS_FACTURABLES else None
                moneda_fila = (tarifa or {}).get("moneda") or moneda
            if (unitario is None or not moneda_fila
                    or (moneda_coste and moneda_coste != moneda_fila)):
                incompleto = True
                importe = None
            else:
                moneda_coste = moneda_fila
                importe = float(unitario) * mensajes
                coste += importe
        segmentos.append({"cantidad": int(celda["pacientes"]),
            "resultado": celda.get("resultado", "sin_seleccion"),
            "entrega": "leidos" if celda.get("estado_whatsapp") == "read" else "entregados"
                       if celda.get("estado_whatsapp") == "delivered" else "sin_confirmacion",
            "visto_sin_respuesta": bool(celda.get("estado_whatsapp") == "read" and not celda["respondio"]),
            "respondio": bool(celda["respondio"]),
            "costo": round(importe, 4) if importe is not None else None, "facturables": mensajes})
    datos["segmentos"] = segmentos
    interesados = datos["interacciones"]["interes"]["pacientes"]
    datos["costo"] = {"importe": None if incompleto else round(coste, 4),
                      "moneda": moneda_coste or moneda, "mensajes": mensajes_coste,
                      "base": "enviados_sin_errores", "entregas": datos["resumen"].get("entregados", 0),
                      "por_interesado": round(coste / interesados, 4) if interesados and not incompleto else None}
    envio["fecha"] = envio["fecha_hora"].strftime("%d-%m-%Y %H:%M") if envio.get("fecha_hora") else "—"
    envio["inicio"] = envio["inicio_envio"].strftime("%d-%m-%Y %H:%M") if envio.get("inicio_envio") else "Sin intentos registrados"
    envio["centro"] = catalogo_centros(incluir_inactivas=True).get(envio.get("centro_codigo"), "Emisor histórico")
    return {"envio": envio, **datos}


class SimularEnvioIn(BaseModel):
    solicitud_id: uuid.UUID


def crear_envio_simulado(body: SimularEnvioIn, sesion: dict = Depends(solo_admin)):
    try:
        datos = simulacion_envio.crear(str(body.solicitud_id), sesion.get("usuario", ""))
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion.get("usuario", ""), "envio_simulado_creado", "envios",
                       f"Simulación de 350 mensajes, envío #{datos['envio']['id']}; sin envíos reales.")
    return {"envio_id": datos["envio"]["id"], "simulacion": True}


def _resumen_pacientes_estadisticas(base: str, esp: dict | None,
                                   centro_codigo: str | None) -> tuple[dict, dict]:
    """Suma la base general y las áreas cuando el alcance es toda producción."""
    tablas = [esp["nombre_tabla_base"]] if esp else [None]
    if base == "produccion" and esp is None:
        tablas.extend(a["nombre_tabla_base"] for a in servicio_areas.listar_tablas_areas()
                      if servicio_areas.tabla_valida(a.get("nombre_tabla_base", "")))
    respuestas = {"pendiente": 0, "respondio": 0, "baja": 0, "total": 0}
    interes = {"interesado": 0, "no_interesado": 0, "sin_clasificar": 0, "total": 0}
    for tabla in dict.fromkeys(tablas):
        for destino, valores in (
            (respuestas, _pacientes_por_respuesta(base, tabla=tabla, centro_codigo=centro_codigo)),
            (interes, _pacientes_por_interes(base, tabla=tabla, centro_codigo=centro_codigo)),
        ):
            for clave in destino:
                destino[clave] += int(valores.get(clave) or 0)
    return respuestas, interes


def estadisticas(area_id: int | None = Query(None), base: str = "produccion",
                 centro: str = Query("todos"),
                 sesion: dict = Depends(solo_admin)):
    """Resumen de producción/área o de la base de desarrollo."""
    alcance, _, filtro_esp, args_esp, esp = _alcance_estadisticas(sesion, area_id, base)
    centro = centro if isinstance(centro, str) else "todos"
    if centro != "todos" and centro not in catalogo_centros(incluir_inactivas=True):
        raise HTTPException(422, detail="Centro emisor inválido.")
    filtro_centro = " AND centro_codigo = %s" if centro != "todos" else ""
    args_centro = (centro,) if filtro_centro else ()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT"
            "  SUM(estado_envio = 'enviado') AS enviados,"
            "  SUM(estado_envio = 'error') AS fallidos,"
            "  SUM(estado_envio = 'numero_invalido') AS invalidos,"
            "  SUM(respuesta = 'respondio') AS respondio,"
            "  SUM(respuesta = 'baja') AS baja"
            " FROM log_envios"
            " WHERE fecha_hora >= DATE_FORMAT(CURDATE(), %s)"
            f"   AND {alcance}"
            f"{filtro_esp}{filtro_centro}",
            ("%Y-%m-01", *args_esp, *args_centro),
        )
        mes = cur.fetchone() or {}

        cur.execute(f"SELECT COUNT(*) AS n FROM log_envios WHERE estado_envio = 'enviado' AND {alcance}{filtro_esp}{filtro_centro}",
                    (*args_esp, *args_centro) or None)
        total_enviados = int((cur.fetchone() or {}).get("n", 0))
        # Las respuestas entrantes tienen envio_id NULL: se filtran por tabla.
        # Se cuentan teléfonos únicos para evitar duplicar varias réplicas en
        # el mes. Las respuestas antiguas ya asociadas a un envío se conservan.
        filtro_respuesta_sin_lote = (
            "tabla_pacientes = 'pacientes_dev'" if base == "desarrollo"
            else "COALESCE(tabla_pacientes, '') <> 'pacientes_dev'"
        )
        respuestas_sql = (
            "SELECT CONVERT(numero_telefono USING utf8mb4) COLLATE utf8mb4_unicode_ci"
            " AS telefono FROM log_envios"
            " WHERE fecha_hora >= DATE_FORMAT(CURDATE(), %s)"
            " AND respuesta = 'respondio'"
            f" AND ((envio_id IS NOT NULL AND {alcance})"
            " OR (envio_id IS NULL AND plantilla_clave = 'respuesta'"
            f" AND {filtro_respuesta_sin_lote}))"
            f"{filtro_esp}{filtro_centro}"
        )
        respuestas_args = ("%Y-%m-01", *args_esp, *args_centro)
        tabla_area = esp["nombre_tabla_base"] if esp else None
        if (centro == "todos" and tabla_area and servicio_areas.tabla_valida(tabla_area)
                and {"interesado", "interes_fecha"} <= columnas_tabla(tabla_area, "produccion")):
            # Antes se guardaba la respuesta solo en la primera base que
            # contenía el teléfono. La fecha de interés permite reconocer las
            # respuestas de esa área sin modificar datos históricos.
            respuestas_sql += (
                " UNION ALL SELECT CONVERT(telefono USING utf8mb4)"
                f" COLLATE utf8mb4_unicode_ci FROM {tabla_area}"
                " WHERE interesado = 1 AND interes_fecha >= DATE_FORMAT(CURDATE(), %s)"
            )
            respuestas_args += ("%Y-%m-01",)
        cur.execute(
            f"SELECT COUNT(DISTINCT telefono) AS n FROM ({respuestas_sql}) respuestas",
            respuestas_args,
        )
        respondio_mes = int((cur.fetchone() or {}).get("n", 0))
        if base == "desarrollo":
            cur.execute("SELECT COUNT(*) AS n FROM envios"
                        " WHERE base_datos = 'pacientes_dev' AND area_id IS NULL" + filtro_centro,
                        args_centro or None)
        elif esp:
            cur.execute(
                "SELECT COUNT(*) AS n FROM envios e WHERE e.base_datos <> 'pacientes_dev'"
                " AND (e.area_id = %s OR EXISTS (SELECT 1 FROM log_envios le"
                " WHERE le.envio_id = e.id AND le.area_id = %s))" +
                (" AND e.centro_codigo = %s" if filtro_centro else ""),
                (esp["id"], esp["id"], *args_centro),
            )
        else:
            cur.execute(
                "SELECT COUNT(*) AS n FROM envios WHERE base_datos <> 'pacientes_dev'"
                " AND (base_datos = 'pacientes_prod' OR area_id IS NOT NULL)" + filtro_centro,
                args_centro or None,
            )
        total_batches = int((cur.fetchone() or {}).get("n", 0))

        # Salud del webhook: cuándo llegó el último evento de Meta.
        cur.execute("SELECT COUNT(*) AS n, MAX(recibido) AS ult FROM whatsapp_eventos")
        w = cur.fetchone() or {}
        ult = w.get("ult")
        webhook = {
            "total_eventos": int(w.get("n") or 0),
            "ultimo_evento": ult.strftime("%d-%m-%Y %H:%M") if ult else None,
            "hace_horas": round((time.time() - ult.timestamp()) / 3600, 1) if ult else None,
        }

    enviados_mes = int(mes.get("enviados") or 0)
    centro_estadisticas = centro if centro != "todos" else None
    pacientes_respuesta, pacientes_interes = _resumen_pacientes_estadisticas(
        base, esp, centro_estadisticas)
    return {
        "mes": time.strftime("%Y-%m"),
        "base": base,
        "centro": centro,
        "area": ({"id": esp["id"], "nombre_visible": esp["nombre_visible"]} if esp else None),
        "enviados_mes": enviados_mes,
        "fallidos_mes": int(mes.get("fallidos") or 0),
        "invalidos_mes": int(mes.get("invalidos") or 0),
        "respondio_mes": respondio_mes,
        "baja_mes": int(mes.get("baja") or 0),
        "total_enviados_historico": total_enviados,
        "total_batches": total_batches,
        "pacientes_por_respuesta": pacientes_respuesta,
        "pacientes_por_interes": pacientes_interes,
        "webhook": webhook,
    }


def estadisticas_botones(area_id: int | None = Query(None), base: str = "produccion",
                         centro: str = Query("todos"),
                         sesion: dict = Depends(solo_admin)):
    """Cuenta respuestas de botones recibidas por webhook, sin fijar sus textos.

    El log de respuestas vincula cada clic con la base/área. Para filas antiguas
    sin ID entrante se usa texto, teléfono, emisor y una ventana corta de tiempo.
    """
    _, _, _, _, esp = _alcance_estadisticas(sesion, area_id, base)
    centro = centro if isinstance(centro, str) else "todos"
    if centro != "todos" and centro not in catalogo_centros(incluir_inactivas=True):
        raise HTTPException(422, detail="Centro emisor inválido.")
    filtro_centro = " AND m.centro_codigo = %s" if centro != "todos" else ""
    filtro_area = " AND (le.area_id = %s OR le.tabla_pacientes = %s)" if esp else ""
    parametros = ("%Y-%m-01", *((centro,) if filtro_centro else ()),
                  *((esp["id"], esp["nombre_tabla_base"]) if esp else ()))
    base_log = ("le.tabla_pacientes = 'pacientes_dev'" if base == "desarrollo"
                else "COALESCE(le.tabla_pacientes, '') <> 'pacientes_dev'")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT MIN(TRIM(m.texto)) AS boton, COUNT(*) AS clics,"
            " SUM(m.recibido >= DATE_FORMAT(CURDATE(), %s)) AS clics_mes,"
            " COUNT(DISTINCT m.telefono_paciente) AS pacientes"
            " FROM whatsapp_conversaciones_mensajes m"
            " WHERE m.tipo IN ('button', 'interactive')"
            " AND COALESCE(TRIM(m.texto), '') <> ''"
            f"{filtro_centro}"
            " AND EXISTS (SELECT 1 FROM log_envios le"
            " WHERE le.plantilla_clave = 'respuesta'"
            " AND le.numero_telefono = m.telefono_paciente COLLATE utf8mb4_unicode_ci"
            " AND (BINARY le.wa_phone_id = BINARY m.wa_phone_id OR le.wa_phone_id IS NULL)"
            " AND (BINARY le.whatsapp_message_id = BINARY m.mensaje_id"
            "  OR (le.whatsapp_message_id IS NULL"
            "   AND BINARY le.mensaje = BINARY m.texto"
            "   AND le.fecha_hora BETWEEN m.recibido - INTERVAL 2 MINUTE"
            "                         AND m.recibido + INTERVAL 2 MINUTE))"
            f" AND {base_log}{filtro_area})"
            " GROUP BY LOWER(TRIM(m.texto)) ORDER BY clics DESC, boton",
            parametros,
        )
        registros = cur.fetchall() or []

    filas = []
    por_nombre = {}
    for r in registros:
        etiqueta = (r.get("boton") or "").strip()
        if not etiqueta:
            continue
        fila = {"boton": etiqueta, "tipo": "respuesta", "medible": True,
                "clics": int(r.get("clics") or 0), "clics_mes": int(r.get("clics_mes") or 0),
                "pacientes": int(r.get("pacientes") or 0)}
        filas.append(fila)
        por_nombre[etiqueta.casefold()] = fila

    # Las plantillas actuales también aparecen con cero clics. Una plantilla
    # ya eliminada solo se puede reconstruir si dejó una respuesta registrada.
    for plantilla in leer_plantillas():
        if centro != "todos" and plantilla.get("centro_codigo") != centro:
            continue
        if esp and plantilla.get("area_id") != esp["id"]:
            continue
        for boton in plantilla.get("botones") or []:
            candidatos = [boton]
            if boton.get("accion") == "opciones":
                candidatos.extend({"tipo": "respuesta", "texto": opcion.get("texto")}
                                  for opcion in boton.get("opciones") or [])
            for candidato in candidatos:
                etiqueta = (candidato.get("texto") or "").strip()
                if not etiqueta:
                    continue
                tipo = candidato.get("tipo") or "respuesta"
                clave = etiqueta.casefold()
                if tipo in ("url", "telefono"):
                    if not any(f["boton"].casefold() == clave and f["tipo"] == tipo
                               for f in filas):
                        filas.append({"boton": etiqueta, "tipo": tipo, "medible": False,
                                     "clics": None, "clics_mes": None, "pacientes": None})
                elif clave not in por_nombre:
                    fila = {"boton": etiqueta, "tipo": "respuesta", "medible": True,
                            "clics": 0, "clics_mes": 0, "pacientes": 0}
                    filas.append(fila)
                    por_nombre[clave] = fila
    filas.sort(key=lambda f: (not f["medible"], -(f["clics"] or 0), f["boton"].casefold()))
    return {"filas": filas, "total_clics": sum(f["clics"] or 0 for f in filas if f["medible"]),
            "base": base, "centro": centro,
            "area": {"id": esp["id"], "nombre_visible": esp["nombre_visible"]} if esp else None}


def estadisticas_envios(granularidad: str = Query("mes"), area_id: int | None = Query(None),
                        base: str = "produccion",
                        centro: str = Query("todos"),
                        periodos: str | None = Query(None),
                        sesion: dict = Depends(solo_admin)):
    """Mensajes enviados agrupados por periodo (para el gráfico de barras)."""
    if granularidad not in ("dia", "mes", "anio"):
        raise HTTPException(400, detail="granularidad debe ser dia, mes o anio")
    try:
        seleccion = validar_periodos(periodos, granularidad) if periodos else set()
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    alcance, _, filtro_esp, args_esp, esp = _alcance_estadisticas(sesion, area_id, base)
    centro = centro if isinstance(centro, str) else "todos"
    if centro != "todos" and centro not in catalogo_centros(incluir_inactivas=True):
        raise HTTPException(422, detail="Centro emisor inválido.")
    filtro_centro = " AND centro_codigo = %s" if centro != "todos" else ""
    args_centro = (centro,) if filtro_centro else ()
    # Con selección explícita se incluyen también fechas fuera de la ventana
    # por defecto. El formato se pasa como parámetro para evitar que PyMySQL
    # interprete sus signos de porcentaje al procesar el IN.
    cfg = {
        "dia": ("%Y-%m-%d", "CURDATE() - INTERVAL 29 DAY"),
        "mes": ("%Y-%m", "DATE_FORMAT(CURDATE() - INTERVAL 11 MONTH, '%%Y-%%m-01')"),
        "anio": ("%Y", "DATE_FORMAT(CURDATE() - INTERVAL 5 YEAR, '%%Y-01-01')"),
    }[granularidad]
    fmt, desde = cfg
    filtro_fecha = "" if seleccion else f" AND fecha_hora >= {desde}"
    marcadores = ", ".join("%s" for _ in seleccion)
    filtro_periodos = (f" AND DATE_FORMAT(fecha_hora, %s) IN ({marcadores})"
                       if seleccion else "")
    parametros = (fmt, *(args_esp or ()), *args_centro,
                  *((fmt, *sorted(seleccion)) if seleccion else ()))
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT DATE_FORMAT(fecha_hora, %s) AS dia FROM log_envios"
            " WHERE estado_envio = 'enviado'"
            f"   AND {alcance}"
            f"{filtro_esp}{filtro_centro}"
            " ORDER BY dia",
            ("%Y-%m-%d", *args_esp, *args_centro),
        )
        dias_disponibles = [r["dia"] for r in cur.fetchall() if r.get("dia")]
        meses_disponibles = sorted({dia[:7] for dia in dias_disponibles})
        anios_disponibles = sorted({int(dia[:4]) for dia in dias_disponibles})
        cur.execute(
            "SELECT DATE_FORMAT(fecha_hora, %s) AS periodo, COUNT(*) AS enviados"
            " FROM log_envios"
            " WHERE estado_envio = 'enviado'"
            f"{filtro_fecha}"
            f"   AND {alcance}"
            f"{filtro_esp}{filtro_centro}"
            f"{filtro_periodos}"
            " GROUP BY periodo ORDER BY periodo",
            parametros,
        )
        filas = [{"periodo": r["periodo"], "enviados": int(r["enviados"] or 0)}
                 for r in cur.fetchall()]
    return {
        "granularidad": granularidad,
        "base": base,
        "centro": centro,
        "area": ({"id": esp["id"], "nombre_visible": esp["nombre_visible"]} if esp else None),
        "periodos": sorted(seleccion),
        "anios_disponibles": anios_disponibles,
        "meses_disponibles": meses_disponibles,
        "dias_disponibles": dias_disponibles,
        "filas": filas,
        "total": sum(f["enviados"] for f in filas),
    }


# ===========================================================================
#  Tarifas de WhatsApp (rate card de Meta) y costos de los envíos  — SOLO ADMIN
# ===========================================================================

PRICING_PAGE = "https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing"
_MESES_EN = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], 1)}
_CATS = ("marketing", "utility", "authentication", "service")


def _parse_fecha_efectiva(txt: str) -> str | None:
    m = re.search(r"effective\s+([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", txt or "", re.I)
    if not m:
        return None
    mes = _MESES_EN.get(m.group(1).lower())
    if not mes:
        return None
    try:
        return f"{int(m.group(3)):04d}-{mes:02d}-{int(m.group(2)):02d}"
    except ValueError:
        return None


def _extraer_chile_filas(filas: list[list[str]]) -> dict | None:
    """Saca la fila de Chile de un rate card tabular de Meta."""
    if not filas:
        return None
    efectiva = _parse_fecha_efectiva(filas[0][0] if filas[0] else "")

    idx_h = None
    for i, f in enumerate(filas):
        if f and f[0].strip().lower() in ("market", "country") and "marketing" in ",".join(f).lower():
            idx_h = i
            break
    if idx_h is None:
        return None
    header = [c.strip().lower() for c in filas[idx_h]]

    def col(nombre):
        return next((j for j, h in enumerate(header) if nombre in h), None)

    js = {c: col(c) for c in _CATS}
    for f in filas[idx_h + 1:]:
        if not f or f[0].strip().lower() != "chile":
            continue

        def val(j):
            if j is None or j >= len(f):
                return None
            v = (f[j] or "").strip().lower()
            if v in ("", "n/a", "na", "-", "free"):
                return 0.0 if v == "free" else None
            try:
                return float(v)
            except ValueError:
                return None

        rates = {c: val(js[c]) for c in _CATS}
        moneda = (f[1].strip() if len(f) > 1 else "USD") or "USD"
        return {
            "moneda": {"$US": "USD", "US$": "USD"}.get(moneda, moneda),
            "efectiva_desde": efectiva,
            **rates,
        }
    return None


def _extraer_chile_csv(texto: str) -> dict | None:
    return _extraer_chile_filas(list(_csv.reader(_io.StringIO(texto))))


def _filas_xlsx(datos: bytes) -> list[list[str]]:
    """Lee las celdas de la primera hoja XLSX sin dependencia adicional."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with _zipfile.ZipFile(_io.BytesIO(datos)) as libro:
        if "xl/worksheets/sheet1.xml" not in libro.namelist():
            raise ValueError("El XLSX de Meta no contiene la primera hoja")
        for nombre in ("xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"):
            if nombre in libro.namelist() and libro.getinfo(nombre).file_size > 20_000_000:
                raise ValueError("El XLSX de Meta excede el tamaño admitido")
        compartidas = []
        if "xl/sharedStrings.xml" in libro.namelist():
            raiz = _etree.fromstring(libro.read("xl/sharedStrings.xml"))
            compartidas = ["".join(t.text or "" for t in si.iter(f"{ns}t"))
                           for si in raiz.iter(f"{ns}si")]
        hoja = _etree.fromstring(libro.read("xl/worksheets/sheet1.xml"))
    filas = []
    for fila in hoja.iter(f"{ns}row"):
        valores = []
        for celda in fila.findall(f"{ns}c"):
            ref = re.match(r"[A-Z]+", celda.get("r", ""))
            if not ref:
                continue
            columna = 0
            for letra in ref.group():
                columna = columna * 26 + ord(letra) - ord("A") + 1
            while len(valores) < columna:
                valores.append("")
            valor = celda.findtext(f"{ns}v") or ""
            if celda.get("t") == "s" and valor:
                valor = compartidas[int(valor)]
            elif celda.get("t") == "inlineStr":
                valor = "".join(t.text or "" for t in celda.iter(f"{ns}t"))
            valores[columna - 1] = valor
        filas.append(valores)
    return filas


async def _bajar_tarifarios(urls: list[str]) -> list[bytes]:
    sem = asyncio.Semaphore(16)
    out: list[bytes] = []
    async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0"}) as c:
        async def uno(u):
            async with sem:
                try:
                    r = await c.get(u)
                    if r.status_code == 200 and len(r.content) <= 5_000_000:
                        out.append(r.content)
                    else:
                        log_error("tarifas: descarga de Meta rechazada",
                                  ValueError(f"HTTP {r.status_code}; tamaño {len(r.content)} bytes"))
                except Exception as e:
                    log_error("tarifas: no se pudo descargar un tarifario de Meta", e)
        await asyncio.gather(*[uno(u) for u in urls])
    return out


def _fetch_tarifas_meta() -> list[dict]:
    """Descarga la página de precios de Meta, baja sus rate cards y
    devuelve las tarifas de Chile encontradas (una por rate card distinto)."""
    with httpx.Client(timeout=25, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0"}) as c:
        respuesta = c.get(PRICING_PAGE)
        respuesta.raise_for_status()
        pg = respuesta.text

    reales, vistos = [], set()
    for L in re.findall(r'href="(https://l\.facebook\.com/l\.php\?u=[^"]+\.csv[^"]*)"', pg):
        m = re.search(r'[?&]u=([^&]+)', _html.unescape(L))
        if not m:
            continue
        u = urllib.parse.unquote(m.group(1))
        if u.split("?")[0] in vistos:
            continue
        vistos.add(u.split("?")[0])
        reales.append(u)
    if not reales:
        return []

    archivos = asyncio.run(_bajar_tarifarios(reales))
    resultados, hashes = [], set()
    for archivo in archivos:
        try:
            if archivo.startswith(b"PK\x03\x04"):
                filas = _filas_xlsx(archivo)
                ch = _extraer_chile_filas(filas)
                buffer = _io.StringIO()
                _csv.writer(buffer).writerows(filas)
                txt = buffer.getvalue()
            else:
                txt = archivo.decode("utf-8-sig")
                ch = _extraer_chile_csv(txt)
        except Exception as e:
            log_error("tarifas: formato de rate card no reconocido", e)
            continue
        if not ch or not any(ch.get(c) for c in ("marketing", "utility", "authentication")):
            continue
        h = hashlib.sha256(
            "|".join(str(ch.get(c)) for c in ("moneda", "efectiva_desde", *_CATS)).encode("utf-8")
        ).hexdigest()
        if h in hashes:
            continue
        hashes.add(h)
        resultados.append({**ch, "hash": h, "csv_texto": txt})
    return resultados


def _moneda_cuenta() -> str:
    """Moneda de facturación de la cuenta de Meta (CLP, USD, ...)."""
    return (config_get("wa_moneda", "USD") or "USD").strip().upper() or "USD"


def _tarifas_guardadas(moneda: str | None = None, *, exactas=False) -> list[dict]:
    # Los '%' de DATE_FORMAT se escapan como '%%' porque PyMySQL siempre pasa
    # la consulta por mogrify cuando se le entregan parámetros.
    sql = (
        "SELECT id, pais, moneda, marketing, utility, authentication, service,"
        " DATE_FORMAT(efectiva_desde, '%%Y-%%m-%%d') AS efectiva_desde,"
        " DATE_FORMAT(descargada, '%%d-%%m-%%Y %%H:%%i') AS descargada,"
        " UNIX_TIMESTAMP(descargada) * 1000 AS descargada_ms"
        " FROM tarifas_whatsapp"
    )
    args: list = []
    if moneda:
        sql += " WHERE moneda = %s"
        args = [moneda]
    sql += " ORDER BY (efectiva_desde IS NULL), efectiva_desde DESC, id DESC"
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(sql, args)
        filas = cur.fetchall()
    if exactas:
        return filas
    for f in filas:
        for c in _CATS:
            f[c] = float(f[c]) if f[c] is not None else None
    return filas


_tarifa_para_fecha = costos_wa.tarifa_para_fecha


def _tarifa_vigente(tarifas: list[dict]) -> dict | None:
    return _tarifa_para_fecha(tarifas, time.strftime("%Y-%m-%d"))


def _tarifa_proxima(tarifas: list[dict]) -> dict | None:
    hoy = time.strftime("%Y-%m-%d")
    futuras = [t for t in tarifas if t.get("efectiva_desde") and t["efectiva_desde"] > hoy]
    return min(futuras, key=lambda t: t["efectiva_desde"]) if futuras else None


def _obtener_moneda_meta() -> str | None:
    """Usa moneda automática solo si todas las WABA activas coinciden."""
    from snw.whatsapp.whatsapp_service import graph_url
    cfg = config_all(refresh=True)
    canales = [canal for canal in listar_canales(cfg)
               if canal["configured"] and canal.get("wabaId")]
    if not canales:
        return None
    try:
        with httpx.Client(timeout=15) as c:
            monedas = set()
            for canal in canales:
                token = credenciales_centro(canal["phoneNumberId"], cfg)["token"]
                r = c.get(f"{graph_url()}/{canal['wabaId']}",
                          params={"fields": "currency"},
                          headers={"Authorization": f"Bearer {token}"})
                if r.status_code != 200:
                    return None
                moneda = (r.json().get("currency") or "").strip().upper()
                if not moneda:
                    return None
                monedas.add(moneda)
        if len(monedas) == 1:
            return monedas.pop()
    except Exception as e:
        log_error("_obtener_moneda_meta", e)
    return None


def obtener_tarifas(sesion: dict = Depends(solo_admin)):
    moneda = _moneda_cuenta()
    tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
    todas = _tarifas_guardadas()
    return {
        "moneda": moneda,
        "vigente": _tarifa_vigente(tarifas),
        "proxima": _tarifa_proxima(tarifas),
        "usd_vigente": _tarifa_vigente(_tarifas_guardadas("USD")),
        "historial": tarifas,
        "ultima_descarga": todas[0]["descargada"] if todas else None,
        "ultima_descarga_ms": todas[0]["descargada_ms"] if todas else None,
        # Para el cooldown de 24h del botón: cuándo se INTENTÓ la descarga
        # por última vez (se haya guardado un dato nuevo o no) — a
        # diferencia de ultima_descarga_ms, que es de la última fila NUEVA.
        "ultimo_intento_ms": int(config_get("tarifas_ultimo_intento", "0") or 0) or None,
        "nunca_descargada": not todas,
    }


def actualizar_tarifas(sesion: dict = Depends(solo_admin)):
    try:
        encontradas = _fetch_tarifas_meta()
    except Exception as e:
        log_error("actualizar_tarifas: no se pudo descargar de Meta", e)
        raise HTTPException(502, detail=f"No se pudo descargar la página de precios de Meta: {e}")
    if not encontradas:
        log_error("actualizar_tarifas: sin tarifas válidas de Chile",
                  ValueError("Meta no entregó ningún tarifario compatible o descargable"))
        raise HTTPException(502, detail="No se encontró ningún rate card con la fila de Chile en la página de Meta.")

    moneda_meta = _obtener_moneda_meta()
    if moneda_meta:
        config_set({"wa_moneda": moneda_meta})

    # Se guarda el momento del INTENTO (se haya insertado una fila nueva o
    # no), no cuándo cambió el dato: la tarifa de Meta rara vez cambia, así
    # que con INSERT IGNORE casi siempre "nuevas" da 0 y la fila existente
    # no actualiza su propio "descargada" — si el cooldown de 24h del botón
    # se basara en eso, nunca se activaría aunque la descarga en sí (la
    # scrapeada a la página de Meta) se repita en cada clic.
    config_set({"tarifas_ultimo_intento": str(int(time.time() * 1000))})

    nuevas = 0
    with conectar() as conn, conn.cursor() as cur:
        for t in encontradas:
            cur.execute(
                "INSERT IGNORE INTO tarifas_whatsapp"
                " (pais, moneda, marketing, utility, authentication, service, efectiva_desde, hash, fuente, csv_texto)"
                " VALUES ('Chile', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (t["moneda"], t.get("marketing"), t.get("utility"), t.get("authentication"),
                 t.get("service"), t.get("efectiva_desde"), t["hash"], PRICING_PAGE, t["csv_texto"]),
            )
            nuevas += cur.rowcount
        conn.commit()

    moneda = _moneda_cuenta()
    tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
    return {
        "ok": True,
        "moneda": moneda,
        "encontradas": len(encontradas),
        "nuevas": nuevas,
        "cambio": nuevas > 0,
        "vigente": _tarifa_vigente(tarifas),
        "proxima": _tarifa_proxima(tarifas),
    }


def descargar_tarifa_csv(sesion: dict = Depends(solo_admin)):
    moneda = _moneda_cuenta()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT csv_texto FROM tarifas_whatsapp WHERE moneda IN (%s, 'USD')"
            " ORDER BY (moneda <> %s), (efectiva_desde IS NULL), efectiva_desde DESC, id DESC LIMIT 1",
            (moneda, moneda),
        )
        fila = cur.fetchone()
    if not fila or not fila.get("csv_texto"):
        raise HTTPException(404, detail="Todavía no se ha descargado ningún rate card.")
    return PlainTextResponse(
        fila["csv_texto"], media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="whatsapp_tarifas_chile.csv"'},
    )


_CATS_FACTURABLES = costos_wa.CATEGORIAS


def _categorias_por_clave(plantillas=None) -> dict:
    """clave de plantilla -> categoría facturable de Meta.

    Incluye plantillas que se envían como *template* aprobado (tienen un
    `whatsapp_template` configurado) y con categoría facturable, MÁS los
    mensajes de servicio (texto libre): las respuestas automáticas de call
    center van dentro de la ventana de 24 h y Meta las cobra desde el
    01-10-2026 a la tarifa `service` del rate card (antes eran gratuitas
    desde nov-2024, ver documentación de precios de mensajes no-plantilla).
    Si el rate card vigente no trae tarifa de servicio (0/vacía), esos
    mensajes se siguen excluyendo del costo en `estadisticas_costos`.
    """
    m = {}
    for p in (leer_plantillas() if plantillas is None else plantillas):
        cat = (p.get("whatsapp_template_categoria") or "").strip().lower()
        tiene_template = bool((p.get("whatsapp_template") or "").strip())
        if p.get("clave") and tiene_template and cat in _CATS_FACTURABLES:
            m[p["clave"]] = cat
    # Respuestas automáticas del sistema (texto libre, ventana de 24 h):
    # mensaje de servicio (no-plantilla). Toda respuesta automática cuenta
    # para servicio: call center, despedida por baja y bienvenida de vuelta.
    for _c in _CLAVES_RESPUESTA_AUTO:
        m[_c] = "service"
    return m


def _filtros_costos(granularidad, fecha, periodos, categoria, sesion, area_id, base, centro, *, exportar=False):
    if granularidad not in ("dia", "mes", "anio"):
        raise HTTPException(400, detail="granularidad debe ser dia, mes o anio")
    if fecha and periodos:
        raise HTTPException(400, detail="Usa fecha o periodos, no ambos")
    fecha_elegida = None
    if fecha:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha):
                raise ValueError("Formato de fecha inválido")
            fecha_elegida = datetime.date.fromisoformat(fecha)
        except ValueError:
            raise HTTPException(400, detail="fecha debe tener formato AAAA-MM-DD y ser válida")
        granularidad = "dia"
    try:
        seleccion = validar_periodos(periodos, granularidad) if periodos else set()
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    if fecha_elegida:
        seleccion = {fecha_elegida.isoformat()}
    if categoria is not None:
        categoria = (categoria or "").strip().lower()
        if categoria not in _CATS:
            raise HTTPException(400, detail="categoría debe ser marketing, utility, authentication o service")
    fmt = {"dia": "%Y-%m-%d", "mes": "%Y-%m", "anio": "%Y"}[granularidad]
    marcadores_periodos = ", ".join("%s" for _ in seleccion)
    filtro_periodos = (f" AND DATE_FORMAT(fecha_hora, %s) IN ({marcadores_periodos})"
                       if seleccion else "")
    valores_periodos = tuple(sorted(seleccion))
    _, alcance_costos, filtro_esp, args_esp, esp = _alcance_estadisticas(sesion, area_id, base)
    if exportar and base == "produccion":
        alcance_costos = (f"({alcance_costos} OR envio_id IN"
                          " (SELECT id FROM envios WHERE base_datos='paciente_reagendar'))")
    centro = centro if isinstance(centro, str) else "todos"
    if centro != "todos" and centro not in catalogo_centros(incluir_inactivas=True):
        raise HTTPException(422, detail="Centro emisor inválido.")
    filtro_centro = " AND centro_codigo = %s" if centro != "todos" else ""
    args_centro = (centro,) if filtro_centro else ()

    condiciones = alcance_costos + filtro_esp + filtro_centro + filtro_periodos
    parametros = (*args_esp, *args_centro, *((fmt, *valores_periodos) if seleccion else ()))
    return granularidad, fecha_elegida, seleccion, categoria, fmt, centro, esp, condiciones, parametros


def _entregas_servicio_costos(cur, claves_servicio, mes=None):
    # El cupo mensual se comparte entre bases y se aplica antes de los filtros.
    if not claves_servicio:
        return []
    marcadores = ", ".join("%s" for _ in claves_servicio)
    rango = (" AND COALESCE(le.cm_fecha,le.entregado_en,le.fecha_hora)>=%s"
             " AND COALESCE(le.cm_fecha,le.entregado_en,le.fecha_hora)<DATE_ADD(%s, INTERVAL 1 MONTH)" if mes else "")
    cur.execute(
        "SELECT le.id, le.wa_phone_id, le.centro_codigo, le.area_id, le.envio_id, le.tabla_pacientes,"
        " le.cm_precio, COALESCE(le.cm_fecha, le.entregado_en, le.fecha_hora) AS fecha_entrega,"
        " (SELECT e.area_id FROM envios e WHERE e.id = le.envio_id) AS area_lote,"
        " (SELECT e.base_datos FROM envios e WHERE e.id = le.envio_id) AS base_lote"
        " FROM log_envios le"
        " WHERE le.estado_envio = 'enviado'"
        " AND le.estado_whatsapp IN ('delivered', 'read')"
        " AND le.whatsapp_message_id IS NOT NULL AND le.whatsapp_message_id<>''"
        f" AND (le.plantilla_clave IN ({marcadores}) OR le.cm_categoria='service'){rango}",
        tuple(claves_servicio) + ((mes,mes) if mes else ()),
    )
    return list(cur.fetchall())


def _servicio_filtrado(entregas_servicio, centro, base, esp, fmt, seleccion):
    for r, gratis in clasificar_entregas_servicio(entregas_servicio):
        if centro != "todos" and r.get("centro_codigo") != centro:
            continue
        es_dev = (r.get("base_lote") == "pacientes_dev" or
                  (not r.get("base_lote") and r.get("tabla_pacientes") == "pacientes_dev"))
        if (base == "desarrollo") != es_dev:
            continue
        if esp and (r.get("area_id") or r.get("area_lote")) != esp["id"]:
            continue
        fecha = r["fecha_entrega"]
        per = fecha.strftime(fmt)
        if seleccion and per not in seleccion:
            continue
        yield r, r.get("cm_precio") == "gratis" or (gratis and r.get("cm_precio") != "regular"), fecha, per


def _importe_csv_clp(importe, moneda, cambio):
    if importe is None:
        raise HTTPException(422, detail="Faltan tarifas para algunos mensajes. Revisa las tarifas o acota el período.")
    valor = Decimal(str(importe))
    if not valor:
        return "0"
    if moneda == "USD":
        if cambio is None:
            raise HTTPException(409, detail="Indica cuántos pesos chilenos equivale un dólar para convertir los costos en USD.")
        valor = costos_wa.en_pesos(valor, moneda, cambio)
    elif moneda != "CLP":
        raise HTTPException(422, detail="Hay costos sin moneda o en una moneda distinta de CLP y USD.")
    return format(valor.normalize(), "f")


def _filas_csv_costos(grupos):
    # Emitir una fila por mensaje sin construir el archivo entero en memoria.
    yield b"fecha,categoria,canal,corte,por_pagar,descripcion\r\n"
    linea = _io.StringIO()
    escritor = _csv.writer(linea)
    for (dia, importe, descripcion), cantidad in sorted(grupos.items()):
        linea.seek(0)
        linea.truncate()
        escritor.writerow([dia, 2, 3, 0, importe, descripcion])
        fila = linea.getvalue().encode("utf-8")
        for inicio in range(0, cantidad, 1000):
            yield fila * min(1000, cantidad - inicio)


def descargar_costos_csv(granularidad: str = "mes", area_id: int | None = None,
                          base: str = "produccion", centro: str = "todos",
                          categoria: str | None = None, fecha: str | None = None,
                          periodos: str | None = None, cambio: Decimal | None = None,
                          sesion: dict = Depends(solo_admin)):
    if cambio is not None and (not cambio.is_finite() or not 0 < cambio <= 1000000 or cambio.as_tuple().exponent < -6):
        raise HTTPException(422, detail="Indica un tipo de cambio positivo con hasta seis decimales.")
    _, _, seleccion, categoria, fmt, centro, esp, condiciones, parametros = _filtros_costos(
        granularidad, fecha, periodos, categoria, sesion, area_id, base, centro, exportar=True)
    categorias = _categorias_por_clave()
    servicios = [clave for clave, cat in categorias.items() if cat == "service"]
    moneda = _moneda_cuenta()
    tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT DATE(fecha_hora) AS dia, envio_id, plantilla_clave AS clave,"
            " precio_unitario, precio_moneda, precio_categoria, cm_precio, cm_categoria, estado_whatsapp, COUNT(*) AS cantidad"
            " FROM log_envios WHERE estado_envio='enviado' AND COALESCE(estado_whatsapp,'')<>'failed'"
            " AND whatsapp_message_id IS NOT NULL AND whatsapp_message_id<>''"
            " AND plantilla_clave NOT IN ('respuesta','ajuste_manual')"
            " AND (envio_id IS NULL OR envio_id NOT IN (SELECT id FROM envios WHERE base_datos='simulacion'))"
            f" AND {condiciones}"
            " GROUP BY DATE(fecha_hora), envio_id, plantilla_clave, precio_unitario, precio_moneda,"
            " precio_categoria, cm_precio, cm_categoria, estado_whatsapp", parametros)
        envios = cur.fetchall()
        entregas = _entregas_servicio_costos(cur, servicios) if categoria in (None, "service") else []

    grupos = {}
    for fila in envios:
        clave = fila["clave"]
        cat = fila.get("cm_categoria") or fila["precio_categoria"] or categorias.get(clave)
        if categoria and cat != categoria:
            continue
        dia = fila["dia"].isoformat()
        if cat == "service":
            if fila["estado_whatsapp"] in ("delivered", "read"):
                continue  # El cupo se aplica por fecha de entrega, abajo.
            importe, descripcion = "0", "Servicio sin entrega confirmada"
        else:
            precio, divisa = fila["precio_unitario"], fila["precio_moneda"]
            if precio is None:
                tarifa = _tarifa_para_fecha(tarifas, dia) or {}
                precio = costos_wa.unitario(tarifa,cat,dia,marca=fila.get("cm_precio"))
                divisa = tarifa.get("moneda")
            importe = _importe_csv_clp(0 if fila.get("cm_precio")=="gratis" else precio, divisa, cambio)
            descripcion = f"WhatsApp - Envío #{fila['envio_id']}"
        grupo = (dia, importe, descripcion)
        grupos[grupo] = grupos.get(grupo, 0) + fila["cantidad"]
    for _, gratis, entrega, _ in _servicio_filtrado(entregas, centro, base, esp, fmt, seleccion):
        dia = entrega.date().isoformat()
        importe = "0"
        if not gratis:
            tarifa = _tarifa_para_fecha(tarifas, dia) or {}
            precio = costos_wa.unitario(tarifa, "service", dia)
            importe = _importe_csv_clp(precio, tarifa.get("moneda"), cambio)
        grupo = (dia, importe, "WhatsApp - Servicio")
        grupos[grupo] = grupos.get(grupo, 0) + 1
    if not grupos:
        raise HTTPException(404, detail="No hay mensajes enviados para los filtros seleccionados.")
    return StreamingResponse(_filas_csv_costos(grupos), media_type="text/csv", headers={
        "Content-Disposition": "attachment; filename=costos_whatsapp.csv", "Cache-Control": "no-store"})


def estadisticas_costos(granularidad: str = Query("mes"), area_id: int | None = Query(None),
                        base: str = "produccion",
                        centro: str = Query("todos"),
                        categoria: str | None = Query(None),
                        fecha: str | None = Query(None),
                        periodos: str | None = Query(None),
                        sesion: dict = Depends(solo_admin)):
    granularidad, fecha_elegida, seleccion, categoria, fmt, centro, esp, condiciones, parametros = _filtros_costos(
        granularidad, fecha, periodos, categoria, sesion, area_id, base, centro)
    moneda = _moneda_cuenta()
    tarifas = _tarifas_guardadas(moneda) or _tarifas_guardadas("USD")
    cats_clave = _categorias_por_clave()
    claves_servicio = [clave for clave, cat in cats_clave.items() if cat == "service"]

    # Solo api_oficial se factura: el motor simulado no deja message_id.
    # (En bases antiguas sin la columna no se puede distinguir: se cuenta todo.)
    tiene_msgid = "whatsapp_message_id" in columnas_tabla("log_envios")
    col_sim = ", SUM(whatsapp_message_id IS NULL) AS n_sim" if tiene_msgid else ""
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT DATE_FORMAT(fecha_hora, %s) AS periodo, plantilla_clave AS clave, cm_precio, cm_categoria, COUNT(*) AS n{col_sim}"
            " FROM log_envios"
            " WHERE estado_envio = 'enviado'"
            "   AND plantilla_clave NOT IN ('respuesta', 'ajuste_manual')"
            f"   AND {condiciones}"
            " GROUP BY periodo, plantilla_clave, cm_precio, cm_categoria ORDER BY periodo",
            (fmt, *parametros),
        )
        crudo = cur.fetchall()
        # El cupo gratuito se calcula con producción Y desarrollo juntos,
        # antes del filtro visual: es compartido por número emisor y mes.
        entregas_servicio = _entregas_servicio_costos(cur, claves_servicio) if tiene_msgid else []

    periodos: dict[str, dict] = {}
    tot = {"mensajes": 0, "costo": 0.0, "por_categoria": {c: 0 for c in _CATS}}
    excluidos = 0  # mensajes sin categoría facturable
    simulados = 0  # motor simulado: Meta no los cobra ni se cuentan
    emisores_registrados = {r["wa_phone_id"] for r in entregas_servicio if r.get("wa_phone_id")}
    servicio_total = {"entregados": 0, "gratuitos": 0, "pagados": 0,
                      "emisor_desconocido": 0, "emisor_unico_inferido": len(emisores_registrados) == 1}
    def _nuevo_periodo(per):
        return {
            "periodo": per, "mensajes": 0, "costo": 0.0, "excluidos": 0,
            "simulados": 0, "por_categoria": {c: 0 for c in _CATS},
            "servicio": {"entregados": 0, "gratuitos": 0, "pagados": 0},
        }
    for r in crudo:
        per = r["periodo"]
        cat = r.get("cm_categoria") or cats_clave.get(r["clave"])
        if categoria and cat != categoria:
            continue
        n_sim = int(r.get("n_sim") or 0) if tiene_msgid else 0
        if n_sim:
            simulados += n_sim
            periodos.setdefault(per, _nuevo_periodo(per))["simulados"] += n_sim
        if cat == "service":
            continue  # Se cuenta abajo solo si Meta confirmó la entrega.
        n = int(r["n"] or 0) - n_sim
        if n <= 0:
            continue
        if cat not in ("marketing", "utility", "authentication"):
            # Sin categoría facturable (texto libre sin clave, etc.): no se cobra.
            excluidos += n
            periodos.setdefault(per, _nuevo_periodo(per))["excluidos"] += n
            continue
        tarifa = _tarifa_para_fecha(tarifas, per if len(per) >= 7 else per + "-12")
        rate = float(costos_wa.unitario(tarifa,cat,per,marca=r.get("cm_precio")) or 0)
        costo = n * rate

        p = periodos.setdefault(per, _nuevo_periodo(per))
        p["mensajes"] += n
        p["costo"] = round(p["costo"] + costo, 4)
        p["por_categoria"][cat] += n
        tot["mensajes"] += n
        tot["costo"] = round(tot["costo"] + costo, 4)
        tot["por_categoria"][cat] += n

    if categoria in (None, "service"):
        for r, gratis, fecha, per in _servicio_filtrado(entregas_servicio, centro, base, esp, fmt, seleccion):
            p = periodos.setdefault(per, _nuevo_periodo(per))
            p["mensajes"] += 1
            p["por_categoria"]["service"] += 1
            tot["mensajes"] += 1
            tot["por_categoria"]["service"] += 1
            servicio_total["entregados"] += 1
            p["servicio"]["entregados"] += 1
            if not r.get("wa_phone_id"):
                servicio_total["emisor_desconocido"] += 1
            tipo = "gratuitos" if gratis else "pagados"
            servicio_total[tipo] += 1
            p["servicio"][tipo] += 1
            if not gratis:
                tarifa = _tarifa_para_fecha(tarifas, fecha.strftime("%Y-%m-%d"))
                costo = _rate_servicio(tarifa, fecha.strftime("%Y-%m-%d"))
                p["costo"] = round(p["costo"] + costo, 4)
                tot["costo"] = round(tot["costo"] + costo, 4)

    vig = _tarifa_vigente(tarifas)
    return {
        "granularidad": granularidad,
        "base": base,
        "fecha": fecha_elegida.isoformat() if fecha_elegida else None,
        "periodos": sorted(seleccion),
        "area": ({"id": esp["id"], "nombre_visible": esp["nombre_visible"]} if esp else None),
        "moneda": (vig or {}).get("moneda") or moneda,
        "tarifa_vigente": vig,
        "sin_tarifas": not tarifas,
        "filas": [periodos[k] for k in sorted(periodos)],
        "servicio": servicio_total,
        "total": {"mensajes": tot["mensajes"], "costo": round(tot["costo"], 4),
                  "excluidos": excluidos, "simulados": simulados,
                  "por_categoria": tot["por_categoria"]},
    }


# La credencial de este sistema externo es independiente de Meta y se muestra
# una sola vez al desarrollador al rotarla; en la BD queda únicamente su hash.
@app.post("/api/v1/paciente-reagendar/token")
def rotar_token_reagendar(sesion: dict = Depends(solo_dev)):
    token = secrets.token_urlsafe(48)
    config_set({"reagendar_api_token_hash": hashlib.sha256(token.encode()).hexdigest()})
    auditoria_registrar(sesion.get("usuario", ""), "reagendar_token_rotado",
                       "integracion_reagendar", "Credencial reemplazada")
    return {"token": token, "message": "Cópialo ahora: no volverá a mostrarse."}


@app.post("/api/v1/paciente-reagendar/importar-csv", openapi_extra={
    "requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["file"], "properties": {
            "file": {"type": "string", "format": "binary"},
            "modo_prueba": {"type": "boolean", "default": False},
        },
    }}}},
})
async def importar_citas_reagendar(request: Request):
    fase = "configuracion"
    datos = b""
    archivo_leido = False
    resultado = None
    inicio = time.monotonic()
    try:
        cfg = config_all(refresh=True)
        esperado = str(cfg.get("reagendar_api_token_hash") or "")
        if not esperado:
            _log_importacion_csv(request, "INTEGRACION_INACTIVA", estado=503)
            raise HTTPException(503, detail="La integración de citas no está habilitada.")
        ip = request.client.host if request.client else "desconocida"
        fase = "cuota_ip"
        if not paciente_reagendar.consumir_cuota(f"ip:{esperado}:{ip}", 30):
            _log_importacion_csv(request, "CUOTA_IP", estado=429)
            raise HTTPException(429, detail="Demasiadas solicitudes. Inténtalo más tarde.")
        cabecera = request.headers.get("Authorization", "")
        proporcionado = cabecera[7:].strip() if cabecera.startswith("Bearer ") else ""
        huella = hashlib.sha256(proporcionado.encode()).hexdigest()
        if not proporcionado or not secrets.compare_digest(huella, esperado):
            _log_importacion_csv(request, "TOKEN_INVALIDO", estado=401)
            raise HTTPException(401, detail="Credencial de integración no válida.")
        fase = "cuota_token"
        if not paciente_reagendar.consumir_cuota(f"token:{esperado}", 20):
            _log_importacion_csv(request, "CUOTA_TOKEN", estado=429)
            raise HTTPException(429, detail="Demasiadas importaciones. Inténtalo más tarde.")
        fase = "lectura_csv"
        recibidos = 0
        limite_cuerpo = paciente_reagendar.CSV_CARGA_MAX_BYTES + 64 * 1024

        async def recibir_multipart():
            nonlocal recibidos
            evento = await request.receive()
            recibidos += len(evento.get("body", b""))
            if recibidos > limite_cuerpo:
                # Starlette limpia los temporales cuando el parser rechaza el multipart.
                from starlette.formparsers import MultiPartException
                raise MultiPartException("El cuerpo de la importación supera el límite permitido.")
            return evento

        limitada = Request(request.scope, receive=recibir_multipart)
        try:
            async with limitada.form(max_files=1, max_fields=1) as formulario:
                archivo = formulario.get("file")
                if not isinstance(archivo, ArchivoMultipart):
                    raise HTTPException(422, detail="Adjunta el CSV en el campo file.")
                try:
                    modo_prueba = TypeAdapter(bool).validate_python(formulario.get("modo_prueba", False))
                except ValidationError as exc:
                    raise HTTPException(422, detail="El campo modo_prueba debe ser verdadero o falso.") from exc
                datos = await archivo.read(paciente_reagendar.CSV_CARGA_MAX_BYTES + 1)
        except Exception:
            if recibidos > limite_cuerpo:
                raise HTTPException(413, detail="El cuerpo de la importación supera el límite permitido.") from None
            raise
        archivo_leido = True
        if len(datos) > paciente_reagendar.CSV_CARGA_MAX_BYTES:
            raise paciente_reagendar.CsvInvalido("El archivo supera los 50 MB.")
        fase = "validacion_o_guardado"
        dividir = (len(datos) > 5 * 1024 * 1024
                   or datos.count(b"\n") > paciente_reagendar.CSV_MAX_FILAS)
        resultado = await asyncio.to_thread(
            paciente_reagendar.importar_por_partes if dividir else paciente_reagendar.importar,
            datos, cfg, modo_prueba=modo_prueba)
        if modo_prueba and not (resultado["summary"]["inserted"] or
                               resultado["summary"]["alreadyExists"]):
            _log_importacion_csv(request, "PRUEBA_SIN_REGISTROS", estado=422)
            raise HTTPException(422, detail="No se importó ningún registro de prueba válido.")
        resumen = resultado["summary"]
        if resumen.get("rejected") or resumen.get("omittedReasons"):
            motivos = dict(resumen.get("omittedReasons") or {})
            for error in resultado.get("errors") or []:
                codigo = str(error.get("code") or "desconocido")
                motivos[codigo] = motivos.get(codigo, 0) + 1
            codigos = ", ".join(f"{codigo}={cantidad}" for codigo, cantidad in sorted(motivos.items()))
            _log_importacion_csv(request, "REGISTROS_EXCLUIDOS", estado=200,
                                 detalle=f"rechazados={resumen.get('rejected', 0)}; "
                                         f"muestra_motivos={codigos}")
        fase = "auditoria"
        auditoria_registrar("integracion_reagendar", "reagendar_csv", "citas_atendidas",
                           json.dumps({"testMode": modo_prueba, **resumen}, ensure_ascii=False))
        return resultado
    except paciente_reagendar.CsvInvalido as exc:
        estado = 413 if "supera los" in str(exc) and "MB" in str(exc) else 422
        _log_importacion_csv(request, "CSV_INVALIDO", estado=estado, detalle=str(exc))
        raise HTTPException(estado, detail=str(exc)) from exc
    except paciente_reagendar.ModoImportacionIncompatible as exc:
        _log_importacion_csv(request, "UUID_MODO_INCOMPATIBLE", estado=409)
        raise HTTPException(409, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        # Las excepciones de BD pueden incluir parámetros SQL con datos del
        # paciente. Registrar solo etapa, clase y código numérico seguro.
        numero = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        detalle = f"fase={fase}; tipo={type(exc).__name__}"
        if numero is not None:
            detalle += f"; codigo={numero}"
        _log_importacion_csv(request, "FALLO_INTERNO", estado=500, detalle=detalle,
                             exc=exc)
        raise HTTPException(500, detail="No se pudo importar el CSV. Revisa el registro del servidor.") from None
    finally:
        if archivo_leido:
            fallo = sys.exc_info()[1]
            resumen_log = (resultado or {}).get("summary")
            estado_log = ("FALLIDO" if fallo else
                          "COMPLETADO_CON_EXCLUSIONES" if resumen_log and
                          (resumen_log.get("rejected") or resumen_log.get("omittedReasons"))
                          else "COMPLETADO")
            registrar_resultado_csv_remoto(
                estado_log, fase, http_status=(fallo.status_code if isinstance(fallo, HTTPException)
                                               else 500 if fallo else 200),
                resumen=resumen_log, duracion_ms=int((time.monotonic() - inicio) * 1000))


@app.get("/api/v1/paciente-reagendar")
def listar_citas_reagendar(centro: str | None = Query(None),
                          lote_id: int | None = Query(None, ge=1),
                          fecha: datetime.date | None = Query(None),
                          ventana: str | None = Query(None),
                          estado: str | None = Query(None),
                          modo_prueba: bool | None = Query(None),
                          pagina: int = Query(1, ge=1),
                          limite: int = Query(25, ge=1, le=100),
                          sesion: dict = Depends(solo_admin),
                          *, respuesta: Literal["SIN_RESPUESTA", "REAGENDAR", "CONSULTA",
                                                "SOLICITAR_CONSULTA", "RESPUESTA",
                                                "DESINTERES", "BAJA"] | None = None):
    condiciones, args = [], []
    ultima_respuesta = (
        "(SELECT i.accion FROM reagendar_interacciones i"
        " WHERE i.cita_id=r.id ORDER BY i.creado_en DESC, i.mensaje_id DESC LIMIT 1)"
    )
    if lote_id:
        condiciones.append("r.lote_id = %s")
        args.append(lote_id)
    if modo_prueba is not None:
        condiciones.append("r.modo_prueba = %s")
        args.append(int(modo_prueba))
    if centro:
        if centro not in catalogo_centros():
            raise HTTPException(422, detail="Clínica inválida.")
        condiciones.append("r.centro_codigo = %s")
        args.append(centro)
    if fecha:
        condiciones.append("r.fecha = %s")
        args.append(fecha)
    if ventana:
        if ventana not in ("08-14", "14-20"):
            raise HTTPException(422, detail="Ventana inválida.")
        condiciones.append("r.ventana = %s")
        args.append(ventana)
    if estado:
        if estado not in ("PENDIENTE", "PROCESANDO", "ENVIADO", "REINTENTO", "ERROR", "OMITIDO"):
            raise HTTPException(422, detail="Estado inválido.")
        if estado == "ERROR":
            condiciones.append("(r.estado_envio='ERROR' OR (r.estado_envio='ENVIADO'"
                               " AND le.estado_whatsapp='failed'))")
        else:
            condiciones.append("r.estado_envio = %s")
            args.append(estado)
    if respuesta == "SIN_RESPUESTA":
        condiciones.append(f"{ultima_respuesta} IS NULL")
    elif respuesta:
        condiciones.append(f"{ultima_respuesta} = %s")
        args.append(respuesta)
    condiciones.insert(0, "(r.paciente_telefono_normalizado IS NULL OR d.cita_id=r.id)")
    where = " WHERE " + " AND ".join(condiciones)
    origen = (" paciente_reagendar r LEFT JOIN reagendar_destinatarios d"
              " ON d.telefono=r.paciente_telefono_normalizado"
              " AND d.modo_prueba=r.modo_prueba"
              " LEFT JOIN log_envios le ON le.id=r.log_envio_id")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM" + origen + where, tuple(args))
        total = cur.fetchone()["n"]
        cur.execute(
            "SELECT r.id, r.fecha, r.ventana, r.clinica_nombre, r.centro_codigo,"
            " r.paciente_nombre, r.paciente_telefono_normalizado, r.doctor_nombre,"
            " r.inicio_cita, r.lote_id, r.plantilla_clave, r.modo_prueba,"
            " r.estado_envio, r.intentos_envio, r.whatsapp_opt_out, r.envio_id,"
            " r.log_envio_id, d.estado AS destinatario_estado,"
            " r.ultimo_error_codigo, r.ultimo_error_detalle, r.importado_en, le.estado_whatsapp,"
            " le.descripcion_error AS error_entrega,"
            " r.enviado_en, r.whatsapp_message_id, le.entregado_en AS recibido_en,"
            f" {ultima_respuesta} AS ultima_respuesta"
            " FROM" + origen + where +
            " ORDER BY r.id DESC LIMIT %s OFFSET %s", (*args, limite, (pagina - 1) * limite))
        filas = cur.fetchall()
    numeros_prueba = _numeros_prueba_editables("desarrollo") | _numeros_prueba_editables("produccion")
    for fila in filas:
        fila["puede_enviar_prueba"] = normalizar_telefono(fila.get("paciente_telefono_normalizado") or "") in numeros_prueba
        motivo = paciente_reagendar.motivo_no_reintentar(fila, permitir_incierto=True)
        fila["puede_reintentar"] = motivo is None
        fila["motivo_no_reintentar"] = motivo
        if fila.get("estado_envio") == "ENVIADO" and fila.get("estado_whatsapp") == "failed":
            fila["estado_envio"] = "ERROR"
    return {"total": total, "pagina": pagina, "limite": limite, "items": filas}


@app.post("/api/v1/paciente-reagendar/{cita_id}/enviar-prueba")
async def enviar_prueba_reagendamiento(cita_id: int, sesion: dict = Depends(solo_admin)):
    """Prueba individual real; crea un registro aislado sin alterar la cita original."""
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM paciente_reagendar WHERE id=%s", (cita_id,))
        cita = cur.fetchone()
    if not cita:
        raise HTTPException(404, detail="El paciente de reagendamiento no existe.")
    telefono = normalizar_telefono(cita.get("paciente_telefono_normalizado") or "")
    if not telefono or not es_numero_prueba(telefono):
        raise HTTPException(403, detail="Solo se puede enviar a números de prueba configurados.")
    with conectar() as conn, conn.cursor() as cur:
        if reservas_programadas.telefono_reservado(cur, telefono):
            raise HTTPException(409, detail="El número está reservado para un envío programado.")
    if cita.get("whatsapp_opt_out") or esta_suprimido(telefono) or esta_de_baja(telefono):
        raise HTTPException(409, detail="El número está dado de baja o suprimido.")
    cfg = config_all(refresh=True)
    if cfg.get("metodo_envio") != "api_oficial":
        raise HTTPException(400, detail="Activa api_oficial para enviar una prueba real.")
    codigo = cita.get("centro_codigo")
    try:
        mapa = json.loads(cfg.get("reagendar_plantillas_json") or "{}")
    except (ValueError, TypeError):
        raise HTTPException(409, detail="Revisa la configuración de plantillas de reagendamiento.")
    plantilla = next((p for p in leer_plantillas() if p.get("clave") == mapa.get(codigo)
                      and p.get("centro_codigo") == codigo), None)
    if not plantilla or plantilla.get("whatsapp_template_status") != "APPROVED" or _aprobacion_plantilla(plantilla) != "aprobada":
        raise HTTPException(409, detail="Configura una plantilla de reagendamiento aprobada para esta clínica.")
    emisor = _exigir_centro_envio(codigo)
    vista = presentar_plantilla(plantilla, paciente_reagendar.variables_plantilla_reagendar(cita))
    if vista["errores"]:
        raise HTTPException(400, detail=" ".join(vista["errores"]))
    servicio = WhatsAppService(phone_number_id=emisor["phoneNumberId"])
    if not servicio.configurada():
        raise HTTPException(409, detail="El número emisor de la clínica no está configurado.")
    llave = (plantilla["id"], telefono, codigo)
    with _pruebas_plantilla_lock:
        restante = math.ceil(30 - (time.monotonic() - _pruebas_plantilla_ultima.get(llave, -1e9)))
        if llave in _pruebas_plantilla_en_curso or restante > 0:
            raise HTTPException(429, detail=f"Espera {max(1, restante)} segundos antes de repetir la prueba.")
        _pruebas_plantilla_en_curso.add(llave)
    prueba_id = None
    try:
        # Una copia separada conserva el contexto del botón sin modificar la
        # cita ni las reservas que gobiernan el envío masivo.
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO paciente_reagendar (fecha, ventana, clinica_id, clinica_nombre,"
                        " reservo_cita_uuid, paciente_nombre, paciente_telefono, paciente_telefono_normalizado,"
                        " doctor_nombre, inicio_cita, centro_codigo, modo_prueba, estado_envio, intentos_envio)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1,'PROCESANDO',1)",
                        (cita['fecha'], cita['ventana'], cita.get('clinica_id'), cita['clinica_nombre'],
                         'prueba-' + uuid.uuid4().hex, cita['paciente_nombre'], telefono, telefono,
                         cita.get('doctor_nombre'), cita['inicio_cita'], codigo))
            prueba_id = cur.lastrowid
            conn.commit()
        if not es_numero_prueba(telefono) or esta_suprimido(telefono) or esta_de_baja(telefono):
            raise HTTPException(409, detail="El número ya no está habilitado para la prueba.")
        ok, message_id, error, _ = await servicio.enviar(
            telefono, vista['cuerpo'], plantilla=plantilla, variables=vista['ejemplos'], es_prueba=True)
        if not ok or not message_id:
            raise HTTPException(502, detail=error or "Meta no aceptó la prueba.")
        with _pruebas_plantilla_lock:
            _pruebas_plantilla_ultima[llave] = time.monotonic()
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO log_envios (nombre_paciente, numero_telefono, mensaje, plantilla_clave,"
                        " estado_envio, whatsapp_message_id, estado_whatsapp, wa_phone_id, centro_codigo,"
                        " numero_emisor, tabla_pacientes) VALUES (%s,%s,%s,%s,'enviado',%s,'sent',%s,%s,%s,'paciente_reagendar')",
                        (cita['paciente_nombre'], telefono, vista['cuerpo'], plantilla['clave'], message_id,
                         emisor['phoneNumberId'], codigo, emisor['phoneNumber']))
            log_id = cur.lastrowid
            cur.execute("UPDATE paciente_reagendar SET estado_envio='ENVIADO', enviado_en=UTC_TIMESTAMP(),"
                        " whatsapp_message_id=%s, whatsapp_phone_number_id=%s, whatsapp_numero_emisor=%s,"
                        " plantilla_clave=%s, log_envio_id=%s WHERE id=%s AND estado_envio='PROCESANDO'",
                        (message_id, emisor['phoneNumberId'], emisor['phoneNumber'], plantilla['clave'], log_id, prueba_id))
            if cur.rowcount != 1:
                raise RuntimeError("No se pudo asociar la prueba aceptada")
            conn.commit()
        try:
            auditoria_registrar(sesion.get('usuario', ''), 'reagendar_prueba_enviada',
                               'paciente_reagendar', 'Prueba individual de reagendamiento aceptada por Meta')
        except Exception as exc:
            log_error("reagendar: no se pudo auditar la prueba", exc, solo_tipo=True)
        return {"ok": True, "mensaje": "Meta aceptó la prueba. La entrega debe confirmarse por WhatsApp."}
    except Exception as exc:
        if prueba_id:
            try:
                with conectar() as conn, conn.cursor() as cur:
                    cur.execute("UPDATE paciente_reagendar SET estado_envio='ERROR', ultimo_error_codigo=%s"
                                " WHERE id=%s AND estado_envio='PROCESANDO'", ('PRUEBA_INCIERTA', prueba_id))
                    conn.commit()
            except Exception as guardar_exc:
                log_error("reagendar: no se pudo registrar el resultado de prueba", guardar_exc, solo_tipo=True)
        if isinstance(exc, HTTPException):
            raise
        log_error("reagendar: prueba individual con resultado incierto", exc, solo_tipo=True)
        raise HTTPException(502, detail="No se pudo confirmar la prueba. Revisa WhatsApp antes de repetirla.") from exc
    finally:
        with _pruebas_plantilla_lock:
            _pruebas_plantilla_en_curso.discard(llave)


class ReintentarReagendarIn(BaseModel):
    registros: list[int] = Field(..., min_length=1, max_length=500)
    confirmar_riesgo_duplicado: bool = False


@app.post("/api/v1/paciente-reagendar/reintentar")
def reintentar_reagendamientos(body: ReintentarReagendarIn,
                              sesion: dict = Depends(solo_admin)):
    ids = sorted(set(body.registros))
    if any(i <= 0 for i in ids):
        raise HTTPException(422, detail="Selecciona registros válidos.")
    cfg = config_all(refresh=True)
    if (cfg.get("entorno") != "produccion" or cfg.get("metodo_envio") != "api_oficial"
            or cfg.get("reagendar_envio_activo") != "true"):
        raise HTTPException(409, detail="Activa el procesamiento de citas atendidas en Producción con api_oficial antes de reintentar.")
    mapa = json.loads(cfg.get("reagendar_plantillas_json") or "{}")
    plantillas = {p.get("clave"): p for p in leer_plantillas()}

    def validar(cita):
        codigo = cita["centro_codigo"]
        canal = resolver_centro(codigo, cfg)
        plantilla = plantillas.get(mapa.get(codigo))
        if (not canal.get("configured") or not plantilla
                or plantilla.get("centro_codigo") != codigo
                or plantilla.get("whatsapp_template_status") != "APPROVED"
                or _aprobacion_plantilla(plantilla) != "aprobada"
                or plantilla.get("especial") or _es_plantilla_protegida(plantilla)
                or (plantilla.get("encabezado_media_id") and not plantilla.get("encabezado_meta_registrado"))):
            raise ValueError(f"{codigo}: configura una plantilla aprobada de reagendamiento y su número emisor.")
        vista = presentar_plantilla(plantilla, paciente_reagendar.variables_plantilla_reagendar(cita))
        if vista["errores"]:
            raise ValueError(f"{codigo}: los datos no permiten completar la plantilla de reagendamiento.")

    try:
        resultado = paciente_reagendar.preparar_reintentos_manuales(
            ids, validar, permitir_incierto=body.confirmar_riesgo_duplicado)
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    try:
        auditoria_registrar(sesion.get("usuario", ""), "reagendar_reintento_manual",
                           "paciente_reagendar", f"Reagendamientos seleccionados para reintento: {resultado['encolados']}; "
                           f"riesgo de duplicado confirmado: {body.confirmar_riesgo_duplicado}")
    except Exception as exc:
        log_error("auditar reintento manual de reagendamientos", exc, solo_tipo=True)
    return resultado


@app.get("/api/v1/paciente-reagendar/borrado/resumen")
def resumen_borrado_reagendar(sesion: dict = Depends(solo_admin)):
    return paciente_reagendar.resumen_borrado_pacientes()


@app.delete("/api/v1/paciente-reagendar/borrado/todos")
def eliminar_todos_reagendar(sesion: dict = Depends(solo_admin)):
    resultado = paciente_reagendar.eliminar_todos_sin_envio()
    auditoria_registrar(sesion.get("usuario", ""), "reagendar_pacientes_eliminados",
                       "paciente_reagendar",
                       f"Pacientes retirados antes del envío: {resultado['pacientes_eliminados']}")
    return resultado


@app.get("/api/v1/paciente-reagendar/pruebas/borrado/resumen")
def resumen_borrado_pruebas_reagendar(sesion: dict = Depends(solo_admin)):
    return paciente_reagendar.resumen_borrado_pruebas()


@app.delete("/api/v1/paciente-reagendar/pruebas/borrado")
def eliminar_pruebas_reagendar(sesion: dict = Depends(solo_admin)):
    resultado = paciente_reagendar.eliminar_pruebas()
    if resultado["pacientes_eliminados"]:
        auditoria_registrar(sesion.get("usuario", ""), "reagendar_pruebas_eliminadas",
                           "paciente_reagendar",
                           f"Registros de prueba retirados manualmente: {resultado['pacientes_eliminados']}")
    return resultado


@app.delete("/api/v1/paciente-reagendar/{cita_id}")
def eliminar_paciente_reagendar(cita_id: int, sesion: dict = Depends(solo_admin)):
    """Retira una cita individual todavía no contactada por WhatsApp."""
    try:
        resultado = paciente_reagendar.eliminar_paciente_sin_envio(cita_id)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion.get("usuario", ""), "reagendar_paciente_eliminado",
                       str(cita_id), "Paciente retirado antes del envío")
    return resultado


@app.get("/api/v1/paciente-reagendar/lotes")
def listar_lotes_reagendar(limite: int = Query(50, ge=1, le=200),
                          pagina: int = Query(1, ge=1),
                          sesion: dict = Depends(solo_admin)):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT l.id, l.fecha, l.ventana, l.recibido_en, l.programado_para,"
            " l.estado, l.aplazado_en, l.aplazado_por, l.motivo_aplazamiento,"
            " l.creados, l.rechazados, l.repetidos, l.recibidos,"
            " SUM(CASE WHEN le.estado_whatsapp IN ('delivered','read')"
            " THEN 1 ELSE 0 END) AS recibidos_pacientes,"
            " SUM(CASE WHEN r.estado_envio='OMITIDO' THEN 1 ELSE 0 END) AS omitidos,"
            " SUM(CASE WHEN r.estado_envio IN ('PENDIENTE','REINTENTO','PROCESANDO')"
            " THEN 1 ELSE 0 END) AS pendientes,"
            " SUM(CASE WHEN r.ultimo_error_codigo IS NOT NULL THEN 1 ELSE 0 END) AS con_error"
            ", SUM(CASE WHEN r.estado_envio IN ('PROCESANDO','ENVIADO')"
            " OR r.intentos_envio > 0 OR r.whatsapp_opt_out = 1 OR r.envio_id IS NOT NULL"
            " OR r.log_envio_id IS NOT NULL OR r.whatsapp_message_id IS NOT NULL"
            " THEN 1 ELSE 0 END) AS no_eliminables"
            " FROM reagendar_lotes l LEFT JOIN paciente_reagendar r ON r.lote_id=l.id"
            " LEFT JOIN log_envios le ON le.id=r.log_envio_id"
            " GROUP BY l.id ORDER BY l.id DESC LIMIT %s OFFSET %s",
            (limite, (pagina - 1) * limite))
        return cur.fetchall()


@app.delete("/api/v1/paciente-reagendar/lotes/{lote_id}")
def eliminar_lote_reagendar(lote_id: int, sesion: dict = Depends(solo_admin)):
    """Borra los pacientes de una carga CSV que todavía no empezó a enviarse."""
    try:
        resultado = paciente_reagendar.eliminar_carga_sin_envios(lote_id)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion.get("usuario", ""), "reagendar_carga_eliminada",
                       str(lote_id),
                       f"Carga remota eliminada; pacientes: {resultado['pacientes_eliminados']}")
    return resultado


@app.get("/api/v1/paciente-reagendar/lotes/{lote_id}/vista-previa")
def vista_previa_lote_reagendar(lote_id: int, sesion: dict = Depends(solo_admin)):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, estado FROM reagendar_lotes WHERE id=%s", (lote_id,))
        if not cur.fetchone():
            raise HTTPException(404, detail="Carga no encontrada.")
        cur.execute("SELECT r.centro_codigo, r.paciente_nombre, r.doctor_nombre, r.clinica_nombre"
                    " FROM paciente_reagendar r JOIN (SELECT centro_codigo, MIN(id) AS id"
                    " FROM paciente_reagendar WHERE lote_id=%s AND centro_codigo IS NOT NULL"
                    " GROUP BY centro_codigo) primero ON primero.id=r.id"
                    " ORDER BY r.centro_codigo", (lote_id,))
        ejemplos = cur.fetchall()
    cfg = config_all(refresh=True)
    try:
        mapa = json.loads(cfg.get("reagendar_plantillas_json") or "{}")
    except ValueError:
        mapa = {}
    plantillas = {p.get("clave"): p for p in leer_plantillas()}
    items = []
    for cita in ejemplos:
        codigo = cita["centro_codigo"]
        try:
            canal = resolver_centro(codigo, cfg)
        except ValueError:
            canal = None
        plantilla = plantillas.get(mapa.get(codigo))
        estado = "Disponible" if (canal and canal.get("configured") and plantilla
                 and plantilla.get("centro_codigo") == codigo
                 and plantilla.get("whatsapp_template_status") == "APPROVED"
                 and _aprobacion_plantilla(plantilla) == "aprobada") else "No disponible"
        vista = None
        if plantilla:
            vista = presentar_plantilla(
                plantilla, paciente_reagendar.variables_plantilla_reagendar(cita))
        items.append({"centro": codigo, "clinica": cita["clinica_nombre"],
                      "emisor": canal.get("phoneNumber") if canal else None,
                      "plantilla": plantilla.get("nombre") if plantilla else None,
                      "idioma": plantilla.get("idioma") if plantilla else None,
                      "estado": estado, "ejemplo": vista.get("cuerpo") if vista else None,
                      "errores": vista.get("errores") if vista else []})
    return {"items": items}


class AplazarReagendarIn(BaseModel):
    fecha_local: str = Field(..., max_length=16)
    motivo: str = Field("", max_length=255)


@app.post("/api/v1/paciente-reagendar/lotes/{lote_id}/aplazar")
def aplazar_lote_reagendar(lote_id: int, body: AplazarReagendarIn,
                          sesion: dict = Depends(solo_admin)):
    try:
        nueva_fecha_utc = paciente_reagendar.fecha_local_a_utc(body.fecha_local)
        resultado = paciente_reagendar.aplazar_lote(
            lote_id, nueva_fecha_utc, sesion.get("usuario", ""), body.motivo)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    auditoria_registrar(sesion.get("usuario", ""), "reagendar_aplazar", str(lote_id),
                       f"Nueva programación UTC: {resultado['programado_para']}; motivo: {body.motivo[:100]}")
    return resultado


# Cada módulo mantiene el contrato HTTP de su dominio. `main.py` conserva los
# manejadores mientras su lógica de negocio se migra paulatinamente a servicios.
for registrar in (
    auth.registrar, usuarios.registrar, pacientes.registrar, plantillas.registrar,
    configuracion.registrar, notificaciones.registrar, rutas_estadisticas.registrar,
    areas.registrar, rutas_pacientes_reservo.registrar,
):
    app.include_router(registrar(globals()))

app.include_router(rutas_cm.registrar(solo_dev))
app.include_router(rutas_prepago.registrar(solo_admin, solo_dev))
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="localhost", port=8000)
