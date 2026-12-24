import json
import itertools
import logging
import os
import re
import sys
import tempfile
import threading
import time
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pymysql
from dotenv import load_dotenv
from snw.infraestructura.legacy_config_secrets import leer_credencial_antigua
from snw.pacientes.telefono import normalizar_telefono
from snw.whatsapp.whatsapp_channels import CENTROS, claves_centro
from snw.rendimiento import CursorMedido
from snw.infraestructura import rendimiento as limites
import queue
from snw.reservo.reservo_catalogo import (
    RESERVO_CLINICAS, clave_estado_atendido, clave_estado_verificado, clave_umbral_recuperacion,
    clave_cobertura_recuperacion,
    clave_token,
)

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
LOGS_DIR = BASE_DIR / "logs"
_LOG_LOCK = threading.Lock()
_ZONA_LOG = ZoneInfo("America/Santiago")
_SECUENCIA_LOG = itertools.count(1)
_ACCION_ERROR = ContextVar("snw_accion_error", default=None)
_CAPTURA_CONSOLA_ACCION = ContextVar("snw_captura_consola_accion", default=None)
_STREAMS_CONSOLA_ORIGINALES = {}
_STREAMS_CONSOLA_CAPTURA = {}
TIPO_LOG = r"[A-Za-z_][A-Za-z0-9_-]{0,63}"
_NOMBRE_ERROR_RECIENTE = re.compile(
    rf"errores-(\d{{4}}-\d{{2}}-\d{{2}}_\d{{2}}-\d{{2}}-\d{{2}}-\d{{6}})-\d+-\d+(?:--{TIPO_LOG})?\.log\Z")
_MAX_ERRORES_CONTEXTO = 100


class _BufferConsolaAccion:
    """Captura la salida de consola del contexto de una acción sin cruzar requests."""

    def __init__(self):
        self.inicio = datetime.now(_ZONA_LOG)
        self._archivo = tempfile.SpooledTemporaryFile(
            max_size=1024 * 1024, mode="w+t", encoding="utf-8", newline="\n")
        self._pendientes = {"stdout": "", "stderr": ""}
        self._lock = threading.RLock()
        self._cerrado = False

    @staticmethod
    def _formatear_linea(canal: str, linea: str) -> str:
        ahora = datetime.now(_ZONA_LOG)
        original = linea.rstrip("\r\n")
        segura = _texto_log_seguro(original, limite=None)
        return f"[{ahora:%Y-%m-%d %H:%M:%S%z}] [{canal}] {segura}\n"

    def escribir(self, canal: str, texto: str) -> None:
        if canal not in self._pendientes or not isinstance(texto, str) or not texto:
            return
        with self._lock:
            if self._cerrado:
                return
            combinado = self._pendientes[canal] + texto
            lineas = combinado.splitlines(keepends=True)
            if lineas and not lineas[-1].endswith(("\n", "\r")):
                self._pendientes[canal] = lineas.pop()
            else:
                self._pendientes[canal] = ""
            for linea in lineas:
                self._archivo.write(self._formatear_linea(canal, linea))

    def contenido(self) -> str | None:
        with self._lock:
            if self._cerrado:
                return None
            self._archivo.flush()
            posicion = self._archivo.tell()
            self._archivo.seek(0)
            contenido = self._archivo.read()
            self._archivo.seek(posicion)
            for canal, parcial in self._pendientes.items():
                if parcial:
                    contenido += self._formatear_linea(canal, parcial + " [línea incompleta]")
            return contenido

    def cerrar(self) -> None:
        with self._lock:
            if not self._cerrado:
                self._cerrado = True
                self._archivo.close()


class _StreamConCapturaAccion:
    """Reenvía la consola original y copia sus líneas al contexto activo."""

    def __init__(self, original, canal: str):
        self._original = original
        self._canal = canal

    def write(self, texto):
        captura = _CAPTURA_CONSOLA_ACCION.get()
        if captura is not None:
            captura.escribir(self._canal, texto)
        return self._original.write(texto)

    def __getattr__(self, nombre):
        return getattr(self._original, nombre)


def _instalar_captura_consola_accion() -> None:
    """Enruta stdout/stderr de consola por una copia contextual no invasiva."""
    for canal in ("stdout", "stderr"):
        actual = getattr(sys, canal)
        if isinstance(actual, _StreamConCapturaAccion):
            _STREAMS_CONSOLA_CAPTURA[canal] = actual
            _STREAMS_CONSOLA_ORIGINALES[canal] = actual._original
            continue
        _STREAMS_CONSOLA_ORIGINALES[canal] = actual
        _STREAMS_CONSOLA_CAPTURA[canal] = _StreamConCapturaAccion(actual, canal)
        setattr(sys, canal, _STREAMS_CONSOLA_CAPTURA[canal])

    originales = {id(stream): _STREAMS_CONSOLA_CAPTURA[canal]
                  for canal, stream in _STREAMS_CONSOLA_ORIGINALES.items()}
    loggers = [logging.getLogger(), logging.getLogger("uvicorn.error")]
    loggers.extend(logger for logger in logging.Logger.manager.loggerDict.values()
                   if isinstance(logger, logging.Logger))
    vistos = set()
    for logger in loggers:
        for handler in logger.handlers:
            if id(handler) in vistos or not isinstance(handler, logging.StreamHandler):
                continue
            vistos.add(id(handler))
            reemplazo = originales.get(id(handler.stream))
            if reemplazo is not None:
                try:
                    handler.setStream(reemplazo)
                except (AttributeError, OSError, ValueError):
                    continue


@contextmanager
def accion_de_error(accion, *, captura_independiente=False):
    """Asocia errores y salida de consola a una acción sin cruzar requests."""
    _instalar_captura_consola_accion()
    captura_previa = _CAPTURA_CONSOLA_ACCION.get()
    captura = (_BufferConsolaAccion() if captura_independiente or captura_previa is None
               else captura_previa)
    token_accion = _ACCION_ERROR.set(accion)
    token_captura = _CAPTURA_CONSOLA_ACCION.set(captura)
    try:
        yield
    finally:
        _CAPTURA_CONSOLA_ACCION.reset(token_captura)
        _ACCION_ERROR.reset(token_accion)
        if captura is not captura_previa:
            captura.cerrar()


def _accion_actual(contexto: str) -> str:
    accion = _ACCION_ERROR.get()
    if callable(accion):
        try:
            accion = accion()
        except Exception:
            accion = None
    return _texto_log_seguro(accion or contexto or "No identificada")


def _nombre_log_para(ahora: datetime, secuencia: int, tipo: str = "Error") -> str:
    """Incluye un identificador seguro, separado del mensaje del error."""
    tipo = tipo if re.fullmatch(TIPO_LOG, tipo) else "Error"
    return f"errores-{ahora:%Y-%m-%d_%H-%M-%S-%f}-{os.getpid()}-{secuencia}--{tipo}.log"


def _texto_log_seguro(valor: str, limite: int | None = 1500) -> str:
    """Reduce PII y secretos antes de persistir un diagnóstico."""
    texto = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [oculto]", str(valor))
    texto = re.sub(
        r"(?i)\b([a-z0-9_-]*(?:token|secret|password|passwd|api[_-]?key|"
        r"private[_-]?key|encryption[_-]?key|clave))\b\s*(?:[:=]\s*|\s+)"
        r"['\"]?[^'\"\s,;)&]+",
                   r"\1=[oculto]", texto)
    texto = re.sub(r"(?i)[\w.+-]+@[\w.-]+\.[a-z]{2,}", "[correo]", texto)
    texto = re.sub(r"(?<!\d)\+?\d[\d ().-]{8,}\d(?!\d)", "[numero]", texto)
    return texto if limite is None else texto[:limite]


def _errores_ultimos_cinco_minutos(ahora: datetime) -> tuple[list[str], int]:
    """Lee solo el encabezado de cada archivo previo; nunca anida logs completos."""
    recientes = []
    desde = ahora - timedelta(minutes=5)
    if not LOGS_DIR.is_dir():
        return [], 0
    for ruta in LOGS_DIR.iterdir():
        coincidencia = _NOMBRE_ERROR_RECIENTE.fullmatch(ruta.name)
        if not coincidencia or ruta.is_symlink() or not ruta.is_file():
            continue
        try:
            fecha = datetime.strptime(coincidencia.group(1), "%Y-%m-%d_%H-%M-%S-%f")
            fecha = fecha.replace(tzinfo=_ZONA_LOG)
            if not desde <= fecha < ahora:
                continue
            with ruta.open("rb") as archivo:
                resumen = archivo.readline(2048).decode("utf-8", errors="replace").strip()
                accion = archivo.readline(2048).decode("utf-8", errors="replace").strip()
            if not accion.startswith("Acción: "):
                accion = "Acción: no registrada"
            recientes.append((fecha, f"{resumen} | {accion}"))
        except (OSError, ValueError):
            continue
    recientes.sort(key=lambda item: item[0], reverse=True)
    omitidos = max(0, len(recientes) - _MAX_ERRORES_CONTEXTO)
    return [item[1] for item in recientes[:_MAX_ERRORES_CONTEXTO]], omitidos


def _guardar_error_archivo(contexto: str, exc: BaseException | None = None,
                          *, tipo_archivo: str = "Error") -> None:
    """Crea un archivo exclusivo por error; crea logs/ al necesitarlo."""
    ahora = datetime.now(_ZONA_LOG)
    accion = _accion_actual(contexto)
    mensaje = f"[{ahora:%Y-%m-%d %H:%M:%S%z}] [ERROR] {_texto_log_seguro(contexto)}"
    traza = ""
    if exc is not None:
        codigo = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
        tipo_archivo = type(exc).__name__
        if isinstance(exc, pymysql.MySQLError) and codigo is not None and 1000 <= codigo <= 9999:
            tipo_archivo += f"-{codigo}"
        mensaje += f" | {type(exc).__name__}" + (f" ({codigo})" if codigo is not None else "")
        if exc.__traceback__ is not None:
            # format_tb incluye líneas de código que pueden contener valores
            # sensibles; conservar solo la ubicación de cada frame.
            for frame in traceback.extract_tb(exc.__traceback__):
                traza += (f"\n  {Path(frame.filename).name}:{frame.lineno} "
                          f"en {frame.name}")
    captura = _CAPTURA_CONSOLA_ACCION.get()
    try:
        consola = captura.contenido() if captura is not None else ""
    except (OSError, ValueError):
        consola = None
    if consola is None:
        traza += "\nNo se pudo recuperar la captura de consola de la acción."
    elif consola:
        traza += (f"\nConsola del backend capturada desde el inicio de la acción "
                  f"({captura.inicio:%Y-%m-%d %H:%M:%S%z}) hasta este error:\n{consola.rstrip()}")
    elif captura is not None:
        traza += (f"\nConsola del backend capturada desde el inicio de la acción "
                  f"({captura.inicio:%Y-%m-%d %H:%M:%S%z}): "
                  "no hubo salida de consola antes del error.")
    try:
        with _LOG_LOCK:
            LOGS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            recientes, omitidos = _errores_ultimos_cinco_minutos(ahora)
            seccion = "\nErrores anteriores de los últimos 5 minutos:\n"
            seccion += "\n".join(f"- {item}" for item in recientes) if recientes else "(ninguno)"
            if omitidos:
                seccion += f"\n({omitidos} errores anteriores omitidos)"
            entrada = (mensaje + f"\nAcción: {accion}" + traza + seccion + "\n").encode(
                "utf-8", errors="replace")
            while True:
                ruta = LOGS_DIR / _nombre_log_para(ahora, next(_SECUENCIA_LOG), tipo_archivo)
                try:
                    descriptor = os.open(ruta, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    break
                except FileExistsError:
                    continue
            try:
                restante = entrada
                while restante:
                    restante = restante[os.write(descriptor, restante):]
            finally:
                os.close(descriptor)
        print(f"[ACCIÓN] {accion}", file=sys.stderr, flush=True)
        print(f"[ERRORES ÚLTIMOS 5 MIN] {len(recientes)} anteriores"
              + (f"; {omitidos} omitidos" if omitidos else ""), file=sys.stderr, flush=True)
        for resumen in recientes:
            print(f"  {resumen}", file=sys.stderr, flush=True)
    except OSError as error:
        print(f"[ERROR] No se pudo guardar el archivo de errores ({type(error).__name__}).",
              file=sys.stderr, flush=True)


class _ErroresEstandarArchivo(logging.Handler):
    """Guarda también errores emitidos por logging/ASGI sin alterar su consola."""

    def __init__(self):
        super().__init__(level=logging.ERROR)

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "_snw_archivado", False):
            return
        record._snw_archivado = True
        excepcion = record.exc_info[1] if record.exc_info else None
        _guardar_error_archivo(f"{record.name}: {record.getMessage()}", excepcion)


_ARCHIVO_ERRORES_HANDLER = _ErroresEstandarArchivo()


def instalar_registro_errores() -> None:
    """Cubre errores del logger estándar y de Uvicorn en este proceso."""
    _instalar_captura_consola_accion()
    for nombre in ("", "uvicorn.error"):
        logger = logging.getLogger(nombre)
        if _ARCHIVO_ERRORES_HANDLER not in logger.handlers:
            logger.addHandler(_ARCHIVO_ERRORES_HANDLER)


def log_error(contexto: str, exc: BaseException | None = None,
              *, solo_tipo: bool = False, tipo_archivo: str = "Error") -> None:
    """Registra en consola (stderr) cualquier error, con su traza completa.

    Se usa en todos los bloques try/except del backend para que ningún
    fallo quede silenciado, aunque el flujo continúe."""
    descripcion = type(exc).__name__ if solo_tipo and exc is not None else repr(exc)
    print(f"[ERROR] {contexto}: {descripcion}" if exc is not None else f"[ERROR] {contexto}",
          file=sys.stderr, flush=True)
    if exc is not None and exc.__traceback__ is not None:
        if solo_tipo:
            traceback.print_tb(exc.__traceback__)
        else:
            traceback.print_exception(type(exc), exc, exc.__traceback__)
        sys.stderr.flush()
    _guardar_error_archivo(contexto, exc, tipo_archivo=tipo_archivo)


def registrar_resultado_csv_remoto(estado: str, fase: str, *, http_status: int,
                                  resumen: dict | None = None, duracion_ms: int = 0) -> None:
    """Guarda el cierre de una carga remota sin CSV, identificadores ni credenciales."""
    ahora = datetime.now(_ZONA_LOG)
    campos = ("received", "inserted", "recovered", "eligible", "alreadyExists", "alreadySent",
              "rejected", "parts")
    conteos = {campo: int((resumen or {}).get(campo) or 0) for campo in campos}
    linea = (f"[{ahora:%Y-%m-%d %H:%M:%S%z}] [CSV REMOTO] {estado}"
             f" | HTTP {int(http_status)} | fase={_texto_log_seguro(fase)}"
             f" | duración_ms={max(0, int(duracion_ms))}")
    detalle = " | ".join(f"{campo}={valor}" for campo, valor in conteos.items())
    entrada = f"{linea}\n{detalle}\n"
    tipo = f"--HTTP-{http_status}" if 400 <= http_status <= 599 else ""
    print(entrada, end="", file=sys.stderr, flush=True)
    try:
        with _LOG_LOCK:
            LOGS_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            while True:
                nombre = (f"csv-remoto-{ahora:%Y-%m-%d_%H-%M-%S-%f}-"
                          f"{os.getpid()}-{next(_SECUENCIA_LOG)}{tipo}.log")
                try:
                    descriptor = os.open(LOGS_DIR / nombre, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    break
                except FileExistsError:
                    continue
            try:
                contenido = entrada.encode("utf-8")
                while contenido:
                    contenido = contenido[os.write(descriptor, contenido):]
            finally:
                os.close(descriptor)
    except OSError as error:
        print(f"[ERROR] No se pudo guardar el resultado de la carga CSV ({type(error).__name__}).",
              file=sys.stderr, flush=True)


def _migrar_numeros_prueba_a_produccion(cur) -> None:
    """Copia autorizaciones antiguas de desarrollo una sola vez."""
    marcador = "numeros_prueba_prod_sync_v1"
    cur.execute("INSERT INTO configuracion (clave, valor) VALUES (%s, '0')"
                " ON DUPLICATE KEY UPDATE valor = valor", (marcador,))
    cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (marcador,))
    if (cur.fetchone() or {}).get("valor") == "1":
        return
    cur.execute("SELECT clave, valor FROM configuracion"
                " WHERE clave IN ('numeros_prueba_dev', 'numeros_prueba_prod')"
                " ORDER BY clave FOR UPDATE")
    listas = {fila["clave"]: [n.strip() for n in (fila.get("valor") or "").split(",") if n.strip()]
              for fila in cur.fetchall()}
    produccion = listas.get("numeros_prueba_prod", [])
    existentes = {normalizar_telefono(n) for n in produccion}
    for valor in listas.get("numeros_prueba_dev", []):
        numero = normalizar_telefono(valor)
        if numero and numero not in existentes:
            produccion.append(numero)
            existentes.add(numero)
    cur.execute("UPDATE configuracion SET valor = %s WHERE clave = 'numeros_prueba_prod'",
                (",".join(produccion),))
    cur.execute("UPDATE configuracion SET valor = '1' WHERE clave = %s", (marcador,))

AMBIENTES = {"desarrollo", "produccion"}
TABLAS_PACIENTES = {"desarrollo": "pacientes_dev", "produccion": "pacientes_prod"}


def _migrar_permisos_envios_legacy(permisos: str, rol: str) -> str:
    """Conserva capacidades antiguas sin reotorgarlas tras la migración única."""
    anteriores = [p for p in (permisos or "").split(",") if p]
    nuevos = list(dict.fromkeys(p for p in anteriores if p != "envio_produccion"))
    def agregar(permiso):
        if permiso not in nuevos:
            nuevos.append(permiso)
    if "mensajeria" in anteriores:
        for permiso in ("csv_subir", "envio_manual", "envio_programado"):
            agregar(permiso)
    # No otorgar acceso ampliado a PII durante la migración: antes solo se
    # podían ver datos completos de los pacientes cargados por la propia cuenta.
    if "envio_produccion" in anteriores:
        agregar("envio_manual_directo")
        agregar("envio_programado_directo")
    elif rol == "supervisor" and "envio_programado" in nuevos:
        agregar("envio_programado_directo")
    return ",".join(nuevos)


def _migrar_permisos_acciones_legacy(permisos: str, rol: str) -> str:
    """Una sola vez conserva capacidades existentes al separar acciones sensibles."""
    anteriores = [p for p in (permisos or "").split(",") if p]
    nuevos = list(dict.fromkeys(anteriores))
    def agregar(permiso):
        if permiso not in nuevos:
            nuevos.append(permiso)
    if "mensajeria" in anteriores:
        agregar("pacientes_vaciar")
        agregar("envios_cancelar")
        if rol == "supervisor":
            agregar("envios_decidir")
    if "plantillas_editar" in anteriores:
        agregar("plantillas_eliminar")
    if "call_center_registro" in anteriores and "pacientes_ver_datos" in anteriores:
        agregar("call_center_reintentar")
    return ",".join(nuevos)


# ---------------------------------------------------------------------------
# TODA la configuración vive en la tabla `configuracion` (clave/valor) y se
# edita desde la página de Configuración. En .env quedan solo las credenciales
# de la BASE DE DATOS (DB_*), necesarias para consultar la configuración.
# La primera vez que arranca el backend, la tabla se
# siembra con estos valores por defecto.
# ---------------------------------------------------------------------------
CONFIG_DEFAULTS = {
    # App / envío
    "reservo_tratamientos_cache_minutos": "30",
    **limites.DEFAULTS,
    "entorno": "desarrollo",
    "metodo_envio": "simulado",
    "numeros_prueba_dev": "",
    "numeros_prueba_prod": "",
    # Sesiones: horas de INACTIVIDAD tras las que una sesión expira sola
    # (se renueva con cada acción; 0 = no expiran).
    "sesion_expira_horas": "5",
    # Clave histórica conservada para no romper configuraciones existentes.
    # La baja y la reincorporación ahora pueden repetirse sin límite.
    "anti_flip_flop_dev": "true",
    "intervalo_ms": "1000",
    "url_base": "",
    # Claves históricas de call center: se conservan para no borrar datos de
    # instalaciones anteriores, pero el botón actual usa *_CRM_PHONE_NUMBER
    # del emisor y el mensaje preparado fijo.
    "call_center_url": "https://saludmentalparatodos.cl/telefonosmpt.php",
    "call_center_numeros": "",
    "call_center_boton_mensaje": "Hola, estoy interesado/a en la información que me enviaron.",
    "call_center_boton_mensaje_oferta": "Hola, estoy interesado/a en la oferta que me enviaron.",
    "call_center_aviso_consulta": (
        "🤖 Mensaje automático: Recibimos tu consulta. Pulsa «Ir a call center» "
        "y envía el mensaje preparado para que una persona pueda atenderte."
    ),
    "call_center_patrones_consulta": "{}",
    "call_center_patrones_bot": "{}",
    # Correo (confirmación de envíos en producción)
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_pass": "",
    "smtp_tls": "true",
    "correo_emisor": "",
    "correo_destino": "",
    # WhatsApp Business Cloud API (Meta)
    "wa_token": "",
    "wa_clinicas_adicionales": "[]",
    # Integración de citas atendidas: la credencial se genera por API y solo
    # su huella se conserva aquí. El despacho permanece apagado por defecto.
    "reagendar_api_token_hash": "",
    "reagendar_cors_origen": "https://clientes.crmaxion.cl",
    "reagendar_envio_activo": "false",
    "reagendar_plantillas_json": "{}",
    "reagendar_clinicas_ids": "{}",
    # Política de conservación aplicada por retencion_datos.py. Los plazos
    # son días y se guardan aquí, no en variables de entorno.
    "retencion_datos_dias": "365",
    "retencion_logs_dias": "90",
    "retencion_auditoria_dias": "730",
    "retencion_historial_dias": "730",
    "wa_verify_token": "",
    "wa_app_secret": "",
    "wa_template_nombre": "",
    "wa_template_lang": "es",
    "wa_webhook_path": "/api/whatsapp/webhook",
    "wa_graph_version": "v26.0",
    "wa_moneda": "USD",
    # La clave de Groq vive en configuracion. Conservamos las claves antiguas de
    # Gemini para no borrar credenciales ni preferencias durante la migración.
    "gemini_api_key": "",
    "gemini_limite_hora": "12",
    "groq_api_key": "",
    "groq_limite_hora": "12",
    # Cada tantos minutos se revisa en Meta el estado de las plantillas que
    # todavía no están aprobadas (para detectar la aprobación/el rechazo
    # solas, sin que alguien tenga que consultarlo a mano). Al arrancar el
    # servidor el primer chequeo sale rápido (20 s), no espera el intervalo
    # completo. 0 = desactivado.
    "plantillas_revision_minutos": "2",
    # Cuánto tiempo (minutos) se muestra el aviso «Aprobada recientemente»
    # (lista y editor de plantillas) después de detectar la aprobación.
    "plantillas_badge_aprobada_minutos": "10",
    # Rate limits de la Graph API de Meta. El sistema lee las cabeceras de uso de
    # cuota (`X-App-Usage` / `X-Business-Use-Case-Usage`) y frena los envíos antes
    # de chocar con el límite; ante un 429 espera el tiempo que indica Meta.
    #   wa_rate_limit_activo         : frenado proactivo on/off (el 429 se respeta igual).
    #   wa_rate_limit_umbral_pct     : a partir de este % de cuota se empieza a esperar.
    #   wa_rate_limit_pausa_max_s    : espera máxima entre mensajes al 100% de cuota.
    #   wa_rate_limit_espera_defecto_s: espera tras un 429 sin dato de recuperación.
    #   wa_rate_limit_reintentos     : reintentos de una misma llamada tras un 429.
    "wa_rate_limit_activo": "true",
    "wa_rate_limit_umbral_pct": "80",
    "wa_rate_limit_pausa_max_s": "30",
    "wa_rate_limit_espera_defecto_s": "60",
    "wa_rate_limit_reintentos": "3",
    # Throughput de la Cloud API (msg/s por número; Meta permite 80 por defecto,
    # cuenta entrantes + salientes). Se deja margen. 0 = sin límite de ritmo.
    "wa_throughput_mps": "10",
    # Presupuesto compartido entre procesos por Phone Number ID. La capacidad
    # ampliada nunca se activa automáticamente; el techo seguro sigue en 60/s.
    "wa_dispatch_pair_seconds": "6",
    "wa_dispatch_reserved_percent": "25",
    "wa_dispatch_max_retries": "3",
    "wa_dispatch_backoff_base_seconds": "2",
    "wa_dispatch_backoff_max_seconds": "60",
    # Messaging limit: usuarios ÚNICOS a los que se puede escribir (mensajes
    # iniciados por el negocio) en 24 h. Tiers de Meta: 250 / 2000 / 10000 /
    # 100000 / ilimitado. 0 = sin control. Ajústalo al tier real de la cuenta.
    "wa_messaging_limit_24h": "2000",
}
for _centro in CENTROS:
    for _clave in claves_centro(_centro):
        CONFIG_DEFAULTS[_clave] = ""
    CONFIG_DEFAULTS[f"{_centro}_WSP_RATE_LIMIT_MPS"] = "10"
    CONFIG_DEFAULTS[f"{_centro}_WSP_RATE_LIMIT_MODE"] = "estandar"
    CONFIG_DEFAULTS[f"{_centro}_WSP_RATE_LIMIT_VERIFIED"] = "false"
    CONFIG_DEFAULTS[f"{_centro}_WSP_WABA_ID"] = ""
    CONFIG_DEFAULTS[f"{_centro}_WSP_APP_ID"] = ""
    CONFIG_DEFAULTS[f"{_centro}_CRM_PHONE_NUMBER"] = ""

# Credenciales y filtros de la integración directa a Reservo. Los tres códigos
# son propios de este módulo y no se convierten automáticamente en emisores WA.
for _codigo_reservo in RESERVO_CLINICAS:
    CONFIG_DEFAULTS[clave_token(_codigo_reservo)] = ""
    CONFIG_DEFAULTS[clave_estado_atendido(_codigo_reservo)] = ""
    CONFIG_DEFAULTS[clave_estado_verificado(_codigo_reservo)] = "false"
    CONFIG_DEFAULTS[clave_umbral_recuperacion(_codigo_reservo)] = ""
    CONFIG_DEFAULTS[clave_cobertura_recuperacion(_codigo_reservo)] = "false"

_CLAVES_CENTRO_ANTIGUAS = {
    "SMPT_WSP_PHONE_NUMER": "SMPT_WSP_PHONE_NUMBER",
    "SMPT_WSP_PHONE_NUMER_ID": "SMPT_WSP_PHONE_NUMBER_ID",
    "MS_WSP_CRM_PHONE_NUMER": "MS_WSP_PHONE_NUMBER",
    "MS_WSP_CRM_PHONE_NUMER_ID": "MS_WSP_PHONE_NUMBER_ID",
}


def _migrar_claves_centro(cur) -> None:
    """Traslada claves mal escritas sin pisar datos ni borrar conflictos."""
    claves = tuple(_CLAVES_CENTRO_ANTIGUAS)
    cur.execute("SELECT clave, valor FROM configuracion WHERE clave IN ("
                + ", ".join("%s" for _ in claves) + ") FOR UPDATE", claves)
    for fila in cur.fetchall():
        vieja = fila["clave"]
        nueva = _CLAVES_CENTRO_ANTIGUAS[vieja]
        valor = (fila.get("valor") or "").strip()
        cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (nueva,))
        actual = ((cur.fetchone() or {}).get("valor") or "").strip()
        if actual and valor and actual != valor:
            log_error(f"Migración de {vieja}: conflicto con {nueva}; conservadas ambas claves")
            continue
        if valor and not actual:
            cur.execute("UPDATE configuracion SET valor = %s WHERE clave = %s", (valor, nueva))
        cur.execute("DELETE FROM configuracion WHERE clave = %s", (vieja,))


def _migrar_ids_globales_smpt(cur) -> None:
    """Conserva los IDs heredados en SMPT y retira las claves globales."""
    for vieja, nueva in (("wa_phone_id", "SMPT_WSP_PHONE_NUMBER_ID"),
                         ("wa_app_id", "SMPT_WSP_APP_ID")):
        cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (vieja,))
        fila = cur.fetchone()
        if fila is None:
            continue
        valor = (fila.get("valor") or "").strip()
        cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (nueva,))
        actual = ((cur.fetchone() or {}).get("valor") or "").strip()
        if valor and actual and valor != actual:
            log_error(f"Migración de {vieja}: conflicto con {nueva}; conservadas ambas claves")
            continue
        if valor and not actual:
            cur.execute("UPDATE configuracion SET valor = %s WHERE clave = %s", (valor, nueva))
        cur.execute("DELETE FROM configuracion WHERE clave = %s", (vieja,))


def _reconciliar_lotes_sin_conteos(cur) -> None:
    """Recupera lotes antiguos con resultados registrados y resumen en cero."""
    cur.execute(
        "SELECT id, total_pacientes FROM envios WHERE estado = 'completado'"
        " AND total_pacientes > 0 AND enviados = 0 AND fallidos = 0 AND invalidos = 0"
        " AND fecha_hora < DATE_SUB(NOW(), INTERVAL 30 MINUTE)"
        " ORDER BY id DESC LIMIT 500"
    )
    candidatos = cur.fetchall() or []
    for lote in candidatos:
        cur.execute(
            "SELECT COALESCE(SUM(estado_envio = 'enviado'), 0) AS enviados,"
            " COALESCE(SUM(estado_envio = 'error'), 0) AS fallidos,"
            " COALESCE(SUM(estado_envio = 'numero_invalido'), 0) AS invalidos"
            " FROM log_envios WHERE envio_id = %s", (lote["id"],)
        )
        conteos = cur.fetchone() or {}
        enviados = int(conteos.get("enviados") or 0)
        fallidos = int(conteos.get("fallidos") or 0)
        invalidos = int(conteos.get("invalidos") or 0)
        registrados = enviados + fallidos + invalidos
        if not (enviados or fallidos):
            continue  # Inválidos previos a una aprobación no prueban que el envío comenzara.
        estado = ("error" if registrados < int(lote["total_pacientes"])
                  or (enviados == 0 and fallidos > 0) else "completado")
        cur.execute(
            "UPDATE envios SET enviados = %s, fallidos = %s, invalidos = %s, estado = %s"
            " WHERE id = %s AND estado = 'completado'"
            " AND enviados = 0 AND fallidos = 0 AND invalidos = 0",
            (enviados, fallidos, invalidos, estado, lote["id"]),
        )

_config_cache: dict | None = None
_config_cache_cargado: float = 0.0


def asegurar_tabla_config() -> None:
    """Crea la tabla `configuracion` si no existe y la siembra una sola vez."""
    global _config_cache
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS configuracion ("
                "  clave VARCHAR(60) PRIMARY KEY,"
                "  valor TEXT,"
                "  actualizada DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"
                ") CHARACTER SET utf8mb4"
            )
            for clave, valor in CONFIG_DEFAULTS.items():
                cur.execute(
                    "INSERT IGNORE INTO configuracion (clave, valor) VALUES (%s, %s)",
                    (clave, valor),
                )
            # El WABA global ya no participa en ningún flujo. Retirar también
            # la fila heredada para que no reaparezca en configuraciones.
            cur.execute("DELETE FROM configuracion WHERE clave = 'wa_business_account_id'")
            _migrar_claves_centro(cur)
            _migrar_ids_globales_smpt(cur)
            # Tablas aisladas para consultas de solo lectura a Reservo. No se
            # enlazan con campañas ni bases de pacientes de WhatsApp.
            from snw.reservo.reservo_pacientes import configurar_tablas as _configurar_tablas_reservo
            _configurar_tablas_reservo(cur)
            from snw.reservo.recuperacion_pacientes import configurar_tablas as _configurar_recuperacion
            _configurar_recuperacion(cur)
            from snw.reservo import citas_usuario
            citas_usuario.configurar_tablas(cur)
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_lotes ("
                " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                " fecha DATE NOT NULL, ventana VARCHAR(5) NOT NULL,"
                " recibido_en DATETIME NOT NULL, programado_para DATETIME NULL,"
                " estado VARCHAR(20) NOT NULL DEFAULT 'REVISION',"
                " aplazado_en DATETIME NULL, aplazado_por VARCHAR(100) NULL,"
                " motivo_aplazamiento VARCHAR(255) NULL,"
                " creados INT UNSIGNED NOT NULL DEFAULT 0,"
                " rechazados INT UNSIGNED NOT NULL DEFAULT 0,"
                " repetidos INT UNSIGNED NOT NULL DEFAULT 0,"
                " recibidos INT UNSIGNED NOT NULL DEFAULT 0,"
                " KEY idx_reagendar_lote_vencimiento (estado, programado_para)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_batches ("
                " lote_id BIGINT UNSIGNED NOT NULL, centro_codigo VARCHAR(10) NOT NULL,"
                " envio_id BIGINT UNSIGNED NULL, PRIMARY KEY (lote_id, centro_codigo),"
                " UNIQUE KEY uq_reagendar_batch_envio (envio_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_envios_agrupados ("
                " envio_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,"
                " batch_envio_id BIGINT UNSIGNED NOT NULL,"
                " KEY idx_reagendar_envio_agrupado (batch_envio_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci")
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='reagendar_lotes'")
            _columnas_lote = {r["COLUMN_NAME"] for r in cur.fetchall()}
            for _columna in ("repetidos", "recibidos"):
                if _columna not in _columnas_lote:
                    cur.execute(f"ALTER TABLE reagendar_lotes ADD COLUMN {_columna}"
                                " INT UNSIGNED NOT NULL DEFAULT 0")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS paciente_reagendar ("
                " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
                " lote_id BIGINT UNSIGNED NULL,"
                " fecha DATE NOT NULL, ventana VARCHAR(5) NOT NULL,"
                " clinica_id INT NULL, clinica_nombre VARCHAR(100) NOT NULL,"
                " reservo_cita_uuid VARCHAR(80) COLLATE utf8mb4_bin NOT NULL,"
                " paciente_nombre VARCHAR(200) NOT NULL,"
                " paciente_telefono VARCHAR(40) NULL,"
                " paciente_telefono_normalizado VARCHAR(20) NULL,"
                " doctor_nombre VARCHAR(200) NULL, inicio_cita DATETIME NOT NULL,"
                " centro_codigo VARCHAR(10) NULL,"
                " modo_prueba TINYINT(1) NOT NULL DEFAULT 0,"
                " whatsapp_opt_out TINYINT(1) NOT NULL DEFAULT 0,"
                " estado_envio VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',"
                " intentos_envio INT UNSIGNED NOT NULL DEFAULT 0,"
                " reservado_en DATETIME NULL, reserva_token CHAR(32) NULL,"
                " ultimo_intento_en DATETIME NULL, proximo_reintento_en DATETIME NULL,"
                " enviado_en DATETIME NULL, whatsapp_message_id VARCHAR(255) NULL,"
                " whatsapp_phone_number_id VARCHAR(100) NULL,"
                " whatsapp_numero_emisor VARCHAR(40) NULL,"
                " plantilla_clave VARCHAR(80) NULL, envio_id INT NULL, log_envio_id INT NULL,"
                " ultimo_error_codigo VARCHAR(60) NULL,"
                " ultimo_error_detalle VARCHAR(255) NULL,"
                " importado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
                " ON UPDATE CURRENT_TIMESTAMP,"
                " UNIQUE KEY uq_paciente_reagendar_cita (reservo_cita_uuid),"
                " KEY idx_reagendar_estado (estado_envio, proximo_reintento_en),"
                " KEY idx_reagendar_centro (centro_codigo, estado_envio),"
                " KEY idx_reagendar_telefono (paciente_telefono_normalizado, modo_prueba),"
                " KEY idx_reagendar_fecha (fecha, ventana),"
                " KEY idx_reagendar_wa_id (whatsapp_message_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            # Al retirar la columna del CSV, las filas históricas marcadas sin
            # autorización no deben quedar habilitadas por la nueva consulta.
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='autorizado_contacto'")
            if cur.fetchone():
                cur.execute("UPDATE paciente_reagendar SET estado_envio='OMITIDO',"
                            " ultimo_error_codigo='SIN_AUTORIZACION'"
                            " WHERE autorizado_contacto=0"
                            " AND estado_envio IN ('PENDIENTE','REINTENTO')")
                cur.execute("ALTER TABLE paciente_reagendar DROP COLUMN autorizado_contacto")
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='envio_id'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD COLUMN envio_id INT NULL")
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='lote_id'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD COLUMN lote_id BIGINT UNSIGNED NULL")
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='whatsapp_opt_out'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD COLUMN whatsapp_opt_out"
                            " TINYINT(1) NOT NULL DEFAULT 0")
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='modo_prueba'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD COLUMN modo_prueba"
                            " TINYINT(1) NOT NULL DEFAULT 0")
            cur.execute("SELECT INDEX_NAME FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND INDEX_NAME='idx_reagendar_lote'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD KEY idx_reagendar_lote (lote_id)")
            cur.execute("SELECT 1 FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND COLUMN_NAME='log_envio_id' AND SEQ_IN_INDEX=1 LIMIT 1")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD INDEX idx_reagendar_log (log_envio_id)")
            cur.execute("SELECT INDEX_NAME FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='paciente_reagendar'"
                        " AND INDEX_NAME='idx_reagendar_telefono'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar ADD KEY idx_reagendar_telefono"
                            " (paciente_telefono_normalizado, modo_prueba)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_destinatarios ("
                " telefono VARCHAR(20) NOT NULL,"
                " modo_prueba TINYINT(1) NOT NULL DEFAULT 0,"
                " lote_clave BIGINT UNSIGNED NOT NULL DEFAULT 0,"
                " cita_id BIGINT UNSIGNED NOT NULL,"
                " estado VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',"
                " PRIMARY KEY (telefono, modo_prueba, lote_clave),"
                " KEY idx_reagendar_destinatario_cita (cita_id)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            cur.execute("SHOW COLUMNS FROM paciente_reagendar LIKE 'lote_clave'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE paciente_reagendar DROP INDEX uq_paciente_reagendar_cita,"
                            " ADD lote_clave BIGINT UNSIGNED GENERATED ALWAYS AS (COALESCE(lote_id,0)) STORED,"
                            " ADD UNIQUE KEY uq_reagendar_cita_lote (lote_clave,reservo_cita_uuid)")
            cur.execute("SHOW COLUMNS FROM reagendar_destinatarios LIKE 'lote_clave'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE reagendar_destinatarios DROP PRIMARY KEY,"
                            " ADD lote_clave BIGINT UNSIGNED NOT NULL DEFAULT 0,"
                            " ADD PRIMARY KEY (telefono,modo_prueba,lote_clave)")
            cur.execute("UPDATE reagendar_destinatarios d JOIN paciente_reagendar r ON r.id=d.cita_id"
                        " SET d.lote_clave=r.lote_clave WHERE d.lote_clave=0 AND r.lote_clave<>0")
            # Se reserva un único destinatario por teléfono dentro de cada carga.
            cur.execute(
                "INSERT IGNORE INTO reagendar_destinatarios"
                " (telefono, modo_prueba, lote_clave, cita_id, estado)"
                " SELECT paciente_telefono_normalizado, modo_prueba, lote_clave, id,"
                " CASE WHEN estado_envio='ENVIADO' THEN 'ENVIADO' ELSE 'PENDIENTE' END"
                " FROM paciente_reagendar"
                " WHERE paciente_telefono_normalizado IS NOT NULL"
                " ORDER BY CASE WHEN estado_envio='ENVIADO' THEN 0"
                " WHEN estado_envio IN ('PENDIENTE','REINTENTO','PROCESANDO')"
                " AND centro_codigo IS NOT NULL"
                " AND ultimo_error_codigo IS NULL THEN 1 ELSE 2 END, id"
            )
            cur.execute(
                "UPDATE paciente_reagendar r JOIN reagendar_destinatarios d"
                " ON d.telefono=r.paciente_telefono_normalizado"
                " AND d.modo_prueba=r.modo_prueba"
                " AND d.lote_clave=r.lote_clave"
                " SET r.estado_envio='OMITIDO',"
                " r.ultimo_error_codigo='PACIENTE_DUPLICADO'"
                " WHERE r.id<>d.cita_id"
                " AND r.estado_envio IN ('PENDIENTE','REINTENTO')"
            )
            cur.execute(
                "UPDATE reagendar_destinatarios d JOIN ("
                " SELECT paciente_telefono_normalizado AS telefono, modo_prueba, lote_clave,"
                " MIN(id) AS cita_id FROM paciente_reagendar"
                " WHERE estado_envio='ENVIADO'"
                " AND paciente_telefono_normalizado IS NOT NULL"
                " GROUP BY paciente_telefono_normalizado, modo_prueba, lote_clave"
                " ) enviados ON enviados.telefono=d.telefono"
                " AND enviados.modo_prueba=d.modo_prueba"
                " AND enviados.lote_clave=d.lote_clave"
                " SET d.estado='ENVIADO', d.cita_id=enviados.cita_id"
                " WHERE d.estado<>'ENVIADO'"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_flujo ("
                " cita_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,"
                " estado VARCHAR(30) NOT NULL, actualizado_en DATETIME NOT NULL,"
                " ultimo_mensaje_id VARCHAR(255) NULL,"
                " CONSTRAINT fk_reagendar_flujo_cita FOREIGN KEY (cita_id)"
                " REFERENCES paciente_reagendar(id) ON DELETE CASCADE"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_interacciones ("
                " mensaje_id VARCHAR(255) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,"
                " cita_id BIGINT UNSIGNED NOT NULL, accion VARCHAR(30) NOT NULL,"
                " texto TEXT NULL, mensaje_preparado TEXT NULL, respuesta_id VARCHAR(255) NULL,"
                " respuesta_estado VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',"
                " creado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " KEY idx_reagendar_interaccion_cita (cita_id),"
                " CONSTRAINT fk_reagendar_interaccion_cita FOREIGN KEY (cita_id)"
                " REFERENCES paciente_reagendar(id) ON DELETE CASCADE"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='reagendar_interacciones'"
                        " AND COLUMN_NAME='mensaje_preparado'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE reagendar_interacciones"
                            " ADD COLUMN mensaje_preparado TEXT NULL")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS reagendar_import_quota ("
                " actor_hash CHAR(64) NOT NULL, ventana BIGINT NOT NULL,"
                " intentos INT UNSIGNED NOT NULL DEFAULT 0,"
                " PRIMARY KEY (actor_hash, ventana)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS wa_despacho_canales ("
                " phone_id VARCHAR(64) PRIMARY KEY,"
                " proximo_turno DATETIME(6) NULL,"
                " bloqueado_hasta DATETIME(6) NULL,"
                " mps_actual INT NULL,"
                " aceptados_desde_ajuste INT NOT NULL DEFAULT 0,"
                " ajustado_en DATETIME(6) NULL,"
                " errores_130429 BIGINT NOT NULL DEFAULT 0,"
                " errores_131057 BIGINT NOT NULL DEFAULT 0,"
                " enviados BIGINT NOT NULL DEFAULT 0,"
                " actualizado DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)"
                " ON UPDATE CURRENT_TIMESTAMP(6)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute("SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                        " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'wa_despacho_canales'")
            _columnas_despacho = {r["COLUMN_NAME"] for r in cur.fetchall()}
            for _nombre, _tipo in (("prioridad_hasta", "DATETIME(6) NULL"),
                                   ("mps_actual", "INT NULL"),
                                   ("aceptados_desde_ajuste", "INT NOT NULL DEFAULT 0"),
                                   ("ajustado_en", "DATETIME(6) NULL")):
                if _nombre not in _columnas_despacho:
                    cur.execute(f"ALTER TABLE wa_despacho_canales ADD COLUMN {_nombre} {_tipo}")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS wa_despacho_pares ("
                " phone_id VARCHAR(64) NOT NULL,"
                " destinatario_hash CHAR(64) NOT NULL,"
                " proximo_turno DATETIME(6) NOT NULL,"
                " PRIMARY KEY (phone_id, destinatario_hash),"
                " INDEX idx_pares_expira (proximo_turno)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS gemini_cuotas ("
                "  usuario_hash CHAR(64) NOT NULL,"
                "  ventana_hora BIGINT NOT NULL,"
                "  solicitudes INT NOT NULL DEFAULT 0,"
                "  PRIMARY KEY (usuario_hash, ventana_hora)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS groq_cuotas ("
                "  usuario_hash CHAR(64) NOT NULL,"
                "  ventana_hora BIGINT NOT NULL,"
                "  solicitudes INT NOT NULL DEFAULT 0,"
                "  PRIMARY KEY (usuario_hash, ventana_hora)"
                ") CHARACTER SET utf8mb4"
            )
            # Etiquetas de revisión humana: separadas de la respuesta original
            # y de los estados que gobiernan baja, interés y envíos.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS respuesta_etiquetas ("
                "  log_envio_id INT NOT NULL PRIMARY KEY,"
                "  etiquetas VARCHAR(512) NOT NULL,"
                "  origen ENUM('automatico','manual') NOT NULL DEFAULT 'manual',"
                "  actualizado_por VARCHAR(150) NOT NULL,"
                "  ofensa_detalle TEXT NULL,"
                "  actualizado_en DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
                "    ON UPDATE CURRENT_TIMESTAMP"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'respuesta_etiquetas'"
                " AND COLUMN_NAME = 'origen'"
            )
            if not cur.fetchone():
                # Filas previas fueron creadas por una revisión humana.
                cur.execute(
                    "ALTER TABLE respuesta_etiquetas ADD COLUMN origen"
                    " ENUM('automatico','manual') NOT NULL DEFAULT 'manual'"
                )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'respuesta_etiquetas'"
                " AND COLUMN_NAME = 'ofensa_detalle'"
            )
            if not cur.fetchone():
                cur.execute("ALTER TABLE respuesta_etiquetas"
                            " ADD COLUMN ofensa_detalle TEXT NULL")
            # Corpus sin vínculo al paciente ni metadatos de recepción.
            # Solo almacena la representación de vocabulario cerrado.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS corpus_respuestas ("
                " id BIGINT AUTO_INCREMENT PRIMARY KEY,"
                " texto_desidentificado TEXT NOT NULL"
                ") CHARACTER SET utf8mb4"
            )
            # El corpus anterior se conserva como legado: sus sustituciones
            # [otro] no permiten recuperar el texto original.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS corpus_respuestas_completas ("
                " id BIGINT AUTO_INCREMENT PRIMARY KEY,"
                " mensaje MEDIUMTEXT NOT NULL"
                ") ENGINE=InnoDB CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS corpus_respuestas_origen ("
                " corpus_id BIGINT NOT NULL PRIMARY KEY,"
                " huella CHAR(64) NOT NULL,"
                " KEY idx_corpus_origen_huella (huella),"
                " CONSTRAINT fk_corpus_origen_mensaje FOREIGN KEY (corpus_id)"
                " REFERENCES corpus_respuestas_completas(id) ON DELETE CASCADE"
                ") ENGINE=InnoDB CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE()"
                " AND TABLE_NAME = 'log_envios'"
            )
            if cur.fetchone():
                cur.execute("SELECT COALESCE(MAX(id), 0) AS ultimo FROM log_envios")
                corte = (cur.fetchone() or {}).get("ultimo", 0)
                cur.execute(
                    "INSERT IGNORE INTO configuracion (clave, valor) VALUES"
                    " ('corpus_respuestas_corte_v1', %s)", (str(corte),)
                )
                cur.execute(
                    "INSERT IGNORE INTO configuracion (clave, valor) VALUES"
                    " ('corpus_respuestas_corte_v2', %s)", (str(corte),)
                )
            _migrar_numeros_prueba_a_produccion(cur)
            # Rate card de WhatsApp (tarifas por mensaje descargadas de Meta).
            cur.execute(
                "CREATE TABLE IF NOT EXISTS tarifas_whatsapp ("
                "  id INT AUTO_INCREMENT PRIMARY KEY,"
                "  pais VARCHAR(60) NOT NULL DEFAULT 'Chile',"
                "  moneda VARCHAR(8) DEFAULT 'USD',"
                "  marketing DECIMAL(12,6) NULL,"
                "  utility DECIMAL(12,6) NULL,"
                "  authentication DECIMAL(12,6) NULL,"
                "  service DECIMAL(12,6) NULL,"
                "  efectiva_desde DATE NULL,"
                "  hash CHAR(64) NOT NULL,"
                "  fuente VARCHAR(255) NULL,"
                "  csv_texto MEDIUMTEXT NULL,"
                "  descargada DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  UNIQUE KEY uq_hash (hash)"
                ") CHARACTER SET utf8mb4"
            )
            # Log de las respuestas enviadas a pacientes interesados (mensaje de
            # call center): registra qué número de call center se asignó, para
            # repartir la carga entre los números configurados.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS call_center_log ("
                "  id INT AUTO_INCREMENT PRIMARY KEY,"
                "  paciente_id INT DEFAULT NULL,"
                "  nombre_paciente VARCHAR(150) DEFAULT NULL,"
                "  numero_paciente VARCHAR(20) DEFAULT NULL,"
                "  numero_call_center VARCHAR(20) NOT NULL,"
                "  plantilla_clave VARCHAR(50) DEFAULT NULL,"
                "  automatico TINYINT(1) NOT NULL DEFAULT 0,"
                "  estado ENUM('enviado','error') NOT NULL DEFAULT 'enviado',"
                "  descripcion_error VARCHAR(255) DEFAULT NULL,"
                "  base_datos VARCHAR(50) DEFAULT NULL,"
                "  vista_mensaje TEXT DEFAULT NULL,"
                "  fecha_hora DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  INDEX idx_numero (numero_call_center),"
                "  INDEX idx_fecha (fecha_hora)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'call_center_log'"
                " AND COLUMN_NAME = 'vista_mensaje'"
            )
            if not cur.fetchone():
                cur.execute("ALTER TABLE call_center_log ADD COLUMN vista_mensaje TEXT NULL")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS respuestas_manuales_envios ("
                " solicitud_id CHAR(36) PRIMARY KEY, registro_id INT NOT NULL,"
                " mensaje_entrante VARCHAR(255) NOT NULL, categoria VARCHAR(30) NOT NULL,"
                " centro_codigo VARCHAR(32) NOT NULL, actor VARCHAR(150) NOT NULL,"
                " estado ENUM('procesando','aceptado','error','incierto') NOT NULL DEFAULT 'procesando',"
                " mensaje_meta VARCHAR(255) DEFAULT NULL,"
                " fecha_hora DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS call_center_prueba_interes ("
                " mensaje_id VARCHAR(255) PRIMARY KEY,"
                " telefono VARCHAR(20) NOT NULL,"
                " creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                " INDEX idx_cc_prueba_telefono (telefono)"
                ") CHARACTER SET utf8mb4"
            )
            # Contexto efímero de pruebas individuales, separado de campañas.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS call_center_prueba_envios ("
                " mensaje_id VARCHAR(255) NOT NULL PRIMARY KEY,"
                " telefono VARCHAR(20) NOT NULL, wa_phone_id VARCHAR(100) NOT NULL,"
                " centro_codigo VARCHAR(10) NOT NULL, plantilla_id INT NOT NULL,"
                " ambiente VARCHAR(20) NOT NULL, nombre VARCHAR(150) NOT NULL DEFAULT '',"
                " apellido VARCHAR(150) NOT NULL DEFAULT '', creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " INDEX idx_prueba_telefono (telefono, wa_phone_id, creado)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS call_center_derivaciones ("
                " id BIGINT AUTO_INCREMENT PRIMARY KEY,"
                " telefono VARCHAR(20) NOT NULL,"
                " mensaje_original TEXT NOT NULL,"
                " motivos VARCHAR(255) NOT NULL,"
                " estado ENUM('pendiente','notificado','error','finalizado') NOT NULL DEFAULT 'pendiente',"
                " numero_call_center VARCHAR(20) DEFAULT NULL,"
                " base_datos VARCHAR(50) DEFAULT NULL,"
                " paciente_id INT DEFAULT NULL,"
                " aviso_id VARCHAR(255) DEFAULT NULL,"
                " centro_codigo VARCHAR(8) DEFAULT NULL,"
                " wa_phone_id VARCHAR(64) DEFAULT NULL,"
                " creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                " actualizado DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                " INDEX idx_telefono_estado (telefono, estado, creado),"
                " INDEX idx_creado (creado)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'call_center_derivaciones'"
                " AND COLUMN_NAME IN ('centro_codigo','wa_phone_id')"
            )
            _cols_derivacion = {r["COLUMN_NAME"] for r in cur.fetchall()}
            if "centro_codigo" not in _cols_derivacion:
                cur.execute("ALTER TABLE call_center_derivaciones ADD COLUMN centro_codigo VARCHAR(8) NULL")
            if "wa_phone_id" not in _cols_derivacion:
                cur.execute("ALTER TABLE call_center_derivaciones ADD COLUMN wa_phone_id VARCHAR(64) NULL")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS call_center_derivacion_mensajes ("
                " mensaje_id VARCHAR(255) PRIMARY KEY,"
                " derivacion_id BIGINT NOT NULL,"
                " creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                " INDEX idx_derivacion (derivacion_id),"
                " FOREIGN KEY (derivacion_id) REFERENCES call_center_derivaciones(id)"
                " ON DELETE CASCADE"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS campania_consultas ("
                " wa_phone_id VARCHAR(64) NOT NULL,"
                " telefono VARCHAR(20) NOT NULL,"
                " campania_log_id BIGINT NOT NULL,"
                " primer_mensaje_id VARCHAR(255) NOT NULL,"
                " ultimo_mensaje_id VARCHAR(255) NULL,"
                " estado ENUM('esperando','completada') NOT NULL DEFAULT 'esperando',"
                " creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                " PRIMARY KEY (wa_phone_id, telefono),"
                " KEY idx_campania_consultas_actualizado (actualizado)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
            )
            # Cola local para la futura integración CRM. No se despacha nada
            # fuera de SNW hasta que exista contrato de API y autorización.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS crm_derivaciones_pendientes ("
                " id BIGINT AUTO_INCREMENT PRIMARY KEY,"
                " mensaje_id VARCHAR(255) NOT NULL UNIQUE,"
                " telefono VARCHAR(20) NOT NULL,"
                " mensaje TEXT NOT NULL,"
                " motivos VARCHAR(255) NOT NULL,"
                " centro_codigo VARCHAR(8) NOT NULL,"
                " wa_phone_id VARCHAR(64) NOT NULL,"
                " numero_emisor VARCHAR(20) NOT NULL,"
                " contexto_json MEDIUMTEXT NULL,"
                " estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',"
                " creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                " INDEX idx_crm_centro_estado (centro_codigo, estado, creado)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'crm_derivaciones_pendientes'"
                " AND COLUMN_NAME IN ('numero_emisor', 'contexto_json')"
            )
            _crm_cols = {fila["COLUMN_NAME"] for fila in cur.fetchall()}
            if "numero_emisor" not in _crm_cols:
                cur.execute("ALTER TABLE crm_derivaciones_pendientes"
                            " ADD COLUMN numero_emisor VARCHAR(20) NOT NULL DEFAULT ''")
            if "contexto_json" not in _crm_cols:
                cur.execute("ALTER TABLE crm_derivaciones_pendientes"
                            " ADD COLUMN contexto_json MEDIUMTEXT NULL")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS whatsapp_conversaciones_mensajes ("
                " mensaje_id VARCHAR(255) PRIMARY KEY,"
                " centro_codigo VARCHAR(8) NOT NULL,"
                " wa_phone_id VARCHAR(64) NOT NULL,"
                " numero_emisor VARCHAR(20) NOT NULL,"
                " telefono_paciente VARCHAR(20) NOT NULL,"
                " tipo VARCHAR(30) NOT NULL,"
                " texto TEXT NULL,"
                " recibido DATETIME DEFAULT CURRENT_TIMESTAMP,"
                " INDEX idx_conversacion (wa_phone_id, telefono_paciente, recibido)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute("SHOW COLUMNS FROM whatsapp_conversaciones_mensajes")
            columnas_audio = {fila["Field"] for fila in cur.fetchall()}
            for columna, tipo_sql in (("audio_media_id", "VARCHAR(255) NULL"),
                                      ("audio_transcripcion", "TEXT NULL"),
                                      ("accion_boton", "VARCHAR(30) NULL"),
                                      ("consulta_vence", "DATETIME NULL"),
                                      ("consulta_referencia", "VARCHAR(255) NULL"),
                                      ("consulta_agrupado", "BOOLEAN NOT NULL DEFAULT FALSE")):
                if columna not in columnas_audio:
                    cur.execute(f"ALTER TABLE whatsapp_conversaciones_mensajes ADD COLUMN {columna} {tipo_sql}")
            cur.execute("SHOW INDEX FROM whatsapp_conversaciones_mensajes WHERE Key_name='idx_consulta_vence'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE whatsapp_conversaciones_mensajes ADD INDEX idx_consulta_vence (consulta_vence)")
            # Cuentas de la aplicación (antes en data/usuarios.json).
            cur.execute(
                "CREATE TABLE IF NOT EXISTS usuarios ("
                "  id INT AUTO_INCREMENT PRIMARY KEY,"
                "  usuario VARCHAR(150) NOT NULL,"
                "  nombre VARCHAR(150) NOT NULL DEFAULT '',"
                "  rol ENUM('usuario','supervisor','administrador','desarrollador') NOT NULL DEFAULT 'usuario',"
                "  permisos VARCHAR(500) NOT NULL DEFAULT '',"
                "  clave_hash VARCHAR(255) NOT NULL,"
                "  correo_recuperacion VARCHAR(150) NOT NULL DEFAULT '',"
                "  creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  UNIQUE KEY uq_usuario (usuario)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute("SHOW COLUMNS FROM usuarios LIKE 'clave_hash'")
            if cur.fetchone()["Type"].lower() == "char(64)":
                cur.execute("ALTER TABLE usuarios MODIFY clave_hash VARCHAR(255) NOT NULL")
            # Correo al que llega el enlace de «Olvidé mi contraseña». Para las
            # cuentas cuyo usuario ya es un correo se copia ahí; admin/dev lo
            # completan desde «Mi cuenta».
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'usuarios'"
                "   AND COLUMN_NAME = 'correo_recuperacion'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE usuarios ADD COLUMN correo_recuperacion VARCHAR(150) NOT NULL DEFAULT ''")
            # Cuenta activa/desactivada: un admin/dev puede bloquear el acceso de
            # una cuenta sin borrarla. Todas nacen activas.
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'usuarios'"
                "   AND COLUMN_NAME = 'activo'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE usuarios ADD COLUMN activo TINYINT(1) NOT NULL DEFAULT 1")
            # Enlaces temporales de restablecimiento de contraseña (2 h).
            cur.execute(
                "CREATE TABLE IF NOT EXISTS password_resets ("
                "  token CHAR(64) PRIMARY KEY,"
                "  usuario VARCHAR(150) NOT NULL,"
                "  creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  expira DATETIME NOT NULL,"
                "  usado TINYINT(1) NOT NULL DEFAULT 0,"
                "  INDEX idx_pr_usuario (usuario)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute("DELETE FROM password_resets WHERE usado = 1 OR expira < DATE_SUB(NOW(), INTERVAL 7 DAY)")
            # Enlaces temporales de invitación para crear una cuenta (48 h).
            # Los envía un admin/dev desde Usuarios -> Crear usuario.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS account_invites ("
                "  token CHAR(64) PRIMARY KEY,"
                "  correo VARCHAR(150) NOT NULL,"
                "  invitado_por VARCHAR(150) NOT NULL DEFAULT '',"
                "  creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  expira DATETIME NOT NULL,"
                "  usado TINYINT(1) NOT NULL DEFAULT 0,"
                "  INDEX idx_ai_correo (correo)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'account_invites'"
                "   AND COLUMN_NAME = 'invitado_por'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE account_invites ADD COLUMN invitado_por VARCHAR(150) NOT NULL DEFAULT ''")
            cur.execute("DELETE FROM account_invites WHERE usado = 1 OR expira < DATE_SUB(NOW(), INTERVAL 7 DAY)")
            # Trazabilidad: qué admin/dev invitó, cambió permisos/rol/acceso, etc.
            # a cada cuenta. Se ve en Usuarios -> panel de la cuenta -> Actividad.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS usuarios_auditoria ("
                "  id INT AUTO_INCREMENT PRIMARY KEY,"
                "  fecha_hora DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  actor VARCHAR(150) NOT NULL,"
                "  accion VARCHAR(120) NOT NULL,"
                "  objetivo VARCHAR(150) NOT NULL,"
                "  detalle VARCHAR(500) NOT NULL DEFAULT '',"
                "  INDEX idx_aud_objetivo (objetivo),"
                "  INDEX idx_aud_fecha (fecha_hora)"
                ") CHARACTER SET utf8mb4"
            )
            # Algunas acciones de módulos recientes (por ejemplo, Reservo)
            # superan los 30 caracteres del esquema histórico.
            cur.execute(
                "SELECT CHARACTER_MAXIMUM_LENGTH AS longitud"
                " FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'usuarios_auditoria'"
                " AND COLUMN_NAME = 'accion'"
            )
            columna_accion = cur.fetchone() or {}
            if int(columna_accion.get("longitud") or 0) < 120:
                cur.execute(
                    "ALTER TABLE usuarios_auditoria"
                    " MODIFY COLUMN accion VARCHAR(120) NOT NULL"
                )
            # Envíos masivos programados (pestaña Programados en Mensajería):
            # un usuario los crea para su area (requieren aprobación de un
            # superior); admin/supervisor en cualquier area sin confirmación.
            # El scheduler los ejecuta al vencer (solo aprobados).
            cur.execute(
                "CREATE TABLE IF NOT EXISTS envios_programados ("
                "  id INT AUTO_INCREMENT PRIMARY KEY,"
                "  area_id INT NULL,"
                "  reservo_lista_id INT NULL,"
                "  tabla VARCHAR(64) NOT NULL,"
                "  ambiente VARCHAR(12) NOT NULL DEFAULT 'produccion',"
                "  plantilla_id INT NOT NULL,"
                "  plantilla_nombre VARCHAR(150) NOT NULL DEFAULT '',"
                "  incluir_otras_plantillas TINYINT(1) NOT NULL DEFAULT 0,"
                "  limite INT NULL,"
                "  programado_para DATETIME NOT NULL,"
                "  estado VARCHAR(12) NOT NULL DEFAULT 'pendiente',"
                "  creador VARCHAR(150) NOT NULL DEFAULT '',"
                "  creador_nombre VARCHAR(150) NOT NULL DEFAULT '',"
                "  creado DATETIME DEFAULT CURRENT_TIMESTAMP,"
                "  decidido_por VARCHAR(150) NOT NULL DEFAULT '',"
                "  motivo VARCHAR(255) NOT NULL DEFAULT '',"
                "  token CHAR(32) NULL,"
                "  job_id VARCHAR(16) NULL,"
                "  INDEX idx_prog_estado_fecha (estado, programado_para),"
                "  INDEX idx_prog_creador (creador),"
                "  INDEX idx_prog_token (token),"
                "  INDEX idx_prog_reservo_lista (reservo_lista_id)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='envios_programados'"
                " AND COLUMN_NAME='reservo_lista_id'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE envios_programados ADD COLUMN reservo_lista_id INT NULL AFTER area_id")
            cur.execute("SHOW COLUMNS FROM envios_programados LIKE 'incluir_otras_plantillas'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE envios_programados ADD COLUMN incluir_otras_plantillas"
                            " TINYINT(1) NOT NULL DEFAULT 0")
            cur.execute("SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='envios_programados'"
                        " AND INDEX_NAME='idx_prog_reservo_lista'")
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE envios_programados ADD INDEX idx_prog_reservo_lista (reservo_lista_id)")
            # Pacientes preelegidos por cada programado: la lista se congela al
            # crearlo, para que el envío salga a ese grupo y no a quien aparezca
            # pendiente después. Un paciente no puede quedar en dos programados
            # activos de la misma base (ver _preelegir_pacientes_prog).
            cur.execute("""
                CREATE TABLE IF NOT EXISTS programado_destinatarios (
                  prog_id INT NOT NULL,
                  paciente_id INT NOT NULL,
                  nombre VARCHAR(150) NOT NULL DEFAULT '',
                  telefono VARCHAR(32) NOT NULL DEFAULT '',
                  creado DATETIME DEFAULT CURRENT_TIMESTAMP,
                  INDEX idx_pd_prog (prog_id),
                  INDEX idx_pd_paciente (paciente_id),
                  INDEX idx_pd_telefono (telefono, prog_id)
                ) CHARACTER SET utf8mb4
            """)
            cur.execute("SHOW INDEX FROM programado_destinatarios WHERE Key_name='idx_pd_telefono'")
            if cur.fetchone() is None:
                cur.execute("ALTER TABLE programado_destinatarios ADD INDEX idx_pd_telefono (telefono, prog_id)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS pacientes_sincronizaciones ("
                " id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,"
                " creado DATETIME NOT NULL,"
                " bases LONGTEXT NOT NULL,"
                " INDEX idx_pacientes_sinc_creado (creado)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS pacientes_sincronizaciones_diarias ("
                " fecha DATE PRIMARY KEY,"
                " sincronizacion_id BIGINT UNSIGNED NOT NULL UNIQUE,"
                " finalizada TINYINT(1) NOT NULL DEFAULT 1,"
                " FOREIGN KEY (sincronizacion_id) REFERENCES pacientes_sincronizaciones(id) ON DELETE CASCADE"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
            )
            cur.execute("SHOW COLUMNS FROM pacientes_sincronizaciones_diarias LIKE 'finalizada'")
            if not cur.fetchone():
                try:
                    cur.execute(
                        "ALTER TABLE pacientes_sincronizaciones_diarias"
                        " ADD COLUMN finalizada TINYINT(1) NOT NULL DEFAULT 1"
                    )
                except pymysql.err.OperationalError as exc:
                    if exc.args[0] != 1060:  # Otro proceso añadió la columna.
                        raise
            cur.execute(
                "CREATE TABLE IF NOT EXISTS whatsapp_avisos_unicos ("
                "  telefono VARCHAR(32) NOT NULL,"
                "  tipo VARCHAR(32) NOT NULL,"
                "  enviado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                "  PRIMARY KEY (telefono, tipo)"
                ") CHARACTER SET utf8mb4"
            )
            cur.execute(
                "CREATE TABLE IF NOT EXISTS whatsapp_interacciones_lista ("
                "  mensaje_hash CHAR(64) NOT NULL PRIMARY KEY,"
                "  creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                "  KEY idx_interacciones_lista_creado (creado)"
                ") ENGINE=InnoDB CHARACTER SET utf8mb4"
            )
            # Los avisos ya enviados antes de esta migración también cuentan:
            # no deben repetirse solo por agregar el control de una vez.
            try:
                cur.execute(
                    "INSERT IGNORE INTO whatsapp_avisos_unicos (telefono, tipo, enviado) "
                    "SELECT REPLACE(REPLACE(numero_telefono, '+', ''), ' ', ''), "
                    "CASE plantilla_clave WHEN 'baja_aviso' THEN 'baja' "
                    "WHEN 'retractacion_aviso' THEN 'reintegro' END, MIN(fecha_hora) "
                    "FROM log_envios "
                    "WHERE estado_envio = 'enviado' "
                    "AND plantilla_clave IN ('baja_aviso', 'retractacion_aviso') "
                    "AND COALESCE(numero_telefono, '') <> '' "
                    "GROUP BY REPLACE(REPLACE(numero_telefono, '+', ''), ' ', ''), plantilla_clave"
                )
            except Exception as e:
                log_error("migrar_whatsapp_avisos_unicos", e)
            _sembrar_usuarios(cur)
            # Conserva la procedencia de cada carga CSV para auditoría; la
            # visibilidad de datos se controla por permiso y área, no por autor.
            cur.execute(
                "CREATE TABLE IF NOT EXISTS paciente_csv_accesos ("
                "  tabla_pacientes VARCHAR(64) NOT NULL,"
                "  paciente_id INT NOT NULL,"
                "  usuario_id INT NOT NULL,"
                "  PRIMARY KEY (tabla_pacientes, paciente_id, usuario_id),"
                "  INDEX idx_csv_acceso_usuario (usuario_id)"
                ") CHARACTER SET utf8mb4"
            )
            # Si el login ya es un correo y no hay correo de recuperación, se copia.
            cur.execute(
                "UPDATE usuarios SET correo_recuperacion = LOWER(usuario)"
                " WHERE correo_recuperacion = '' AND usuario LIKE '%@_%._%'"
            )
            # Corrección manual de la respuesta del paciente: gana sobre la
            # señal automática 'pegajosa'. NULL = sin corrección.
            # `interesado`: el paciente mostró interés real ("me interesa", "quiero
            # agendar"…). Se marca solo por webhook o a mano; sobreescribe una baja.
            for tp in ("pacientes_dev", "pacientes_prod"):
                cur.execute(
                    "SELECT"
                    "  (SELECT COUNT(*) FROM information_schema.TABLES"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s) AS tabla,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'respuesta_manual') AS col,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'interesado') AS col_int,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'opt_out_explicito') AS col_exp,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'no_interesado') AS col_noint,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'interes_plantilla_clave') AS col_iplant,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'interes_fecha') AS col_ifecha,"
                    "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                    "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "       AND COLUMN_NAME = 'ultimo_reintegro') AS col_ureint",
                    (tp, tp, tp, tp, tp, tp, tp, tp),
                )
                fila = cur.fetchone() or {}
                if not fila.get("tabla"):
                    continue
                if not fila.get("col"):
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN respuesta_manual VARCHAR(12) NULL")
                    # Traspasa las correcciones manuales antiguas (que antes se
                    # guardaban como filas log 'ajuste_manual') a la nueva columna.
                    cur.execute(
                        f"UPDATE {tp} p SET p.respuesta_manual = ("
                        "  SELECT le.respuesta FROM log_envios le"
                        "  WHERE le.paciente_id = p.id AND le.plantilla_clave = 'ajuste_manual'"
                        "  ORDER BY le.id DESC LIMIT 1)"
                        " WHERE EXISTS (SELECT 1 FROM log_envios le2"
                        "  WHERE le2.paciente_id = p.id AND le2.plantilla_clave = 'ajuste_manual')"
                    )
                if not fila.get("col_int"):
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN interesado TINYINT(1) NOT NULL DEFAULT 0")
                if not fila.get("col_exp"):
                    # 1 = el paciente pidió la baja con sus propias palabras por
                    # WhatsApp (detectado por el webhook); a diferencia de una
                    # baja puesta a mano, esta no se puede editar en el panel de
                    # Pacientes salvo que el propio paciente se retracte (vuelva
                    # a escribir mostrando interés, lo que la borra solo).
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN opt_out_explicito TINYINT(1) NOT NULL DEFAULT 0")
                if not fila.get("col_noint"):
                    # "No me interesa" (botón de la plantilla normal): a diferencia
                    # de una baja, el paciente sigue pudiendo recibir plantillas.
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN no_interesado TINYINT(1) NOT NULL DEFAULT 0")
                if not fila.get("col_iplant"):
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN interes_plantilla_clave VARCHAR(50) NULL")
                if not fila.get("col_ifecha"):
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN interes_fecha DATETIME NULL")
                if not fila.get("col_ureint"):
                    # Fecha de la última vez que el paciente volvió desde estar de
                    # baja (retractación o interés). En producción se usa para
                    # impedir la alternancia baja -> reintegración repetida
                    # (máximo una vez cada 24 h); en desarrollo no aplica.
                    cur.execute(f"ALTER TABLE {tp} ADD COLUMN ultimo_reintegro DATETIME NULL")
                cur.execute(f"UPDATE {tp} SET respuesta_manual = 'respondio' WHERE respuesta_manual = 'click'")

            # El tipo de respuesta 'click' se eliminó: quita el valor del ENUM
            # de log_envios.respuesta (una sola vez) y migra las filas antiguas.
            cur.execute(
                "SELECT COLUMN_TYPE AS t FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'log_envios'"
                "   AND COLUMN_NAME = 'respuesta'"
            )
            ct = (cur.fetchone() or {}).get("t", "")
            if "'click'" in ct:
                cur.execute("UPDATE log_envios SET respuesta = 'respondio' WHERE respuesta = 'click'")
                cur.execute(
                    "ALTER TABLE log_envios MODIFY COLUMN respuesta"
                    " ENUM('pendiente','respondio','baja') DEFAULT 'pendiente'"
                )

            # Facturación de servicio: la franquicia mensual de Meta es por
            # número emisor y se consume cuando el mensaje fue entregado.
            cur.execute(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'log_envios'"
                " AND COLUMN_NAME IN ('wa_phone_id', 'entregado_en')"
            )
            cols_facturacion = {f["COLUMN_NAME"] for f in cur.fetchall()}
            if "wa_phone_id" not in cols_facturacion:
                cur.execute("ALTER TABLE log_envios ADD COLUMN wa_phone_id VARCHAR(64) NULL")
            if "entregado_en" not in cols_facturacion:
                cur.execute("ALTER TABLE log_envios ADD COLUMN entregado_en DATETIME NULL")

            # Emisor histórico: NULL en filas anteriores (nunca se infiere a
            # partir de la configuración actual, que puede cambiar).
            for tabla in ("envios", "envios_programados", "log_envios"):
                cur.execute("SELECT COUNT(*) AS n FROM information_schema.TABLES"
                            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (tabla,))
                if not (cur.fetchone() or {}).get("n"):
                    continue
                cur.execute(
                    "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    " AND COLUMN_NAME IN ('centro_codigo','wa_phone_id','numero_emisor')",
                    (tabla,),
                )
                presentes = {fila["COLUMN_NAME"] for fila in cur.fetchall()}
                for columna, tipo in (("centro_codigo", "VARCHAR(8)"),
                                      ("wa_phone_id", "VARCHAR(64)"),
                                      ("numero_emisor", "VARCHAR(32)")):
                    if columna not in presentes:
                        cur.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo} NULL")

            # Un envío rechazado por el supervisor queda en el historial con su
            # comentario, en vez de borrarse.
            cur.execute(
                "SELECT"
                "  (SELECT COUNT(*) FROM information_schema.TABLES"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios') AS tabla,"
                "  (SELECT COLUMN_TYPE FROM information_schema.COLUMNS"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios' AND COLUMN_NAME = 'estado') AS estado_tipo,"
                "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios' AND COLUMN_NAME = 'comentario') AS tiene_com,"
                "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios' AND COLUMN_NAME = 'usuario') AS tiene_usr,"
                "  (SELECT COUNT(*) FROM information_schema.COLUMNS"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios' AND COLUMN_NAME = 'programado_id') AS tiene_prog"
                ", (SELECT COUNT(*) FROM information_schema.COLUMNS"
                "     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'envios' AND COLUMN_NAME = 'reservo_lista_id') AS tiene_reservo"
            )
            e = cur.fetchone() or {}
            if e.get("tabla"):
                if any(valor not in (e.get("estado_tipo") or "")
                       for valor in ("'pendiente'", "'en_proceso'", "'completado'",
                                     "'cancelado'", "'rechazado'", "'error'")):
                    cur.execute(
                        "ALTER TABLE envios MODIFY COLUMN estado"
                        " ENUM('pendiente','en_proceso','completado','cancelado','rechazado','error')"
                        " NOT NULL DEFAULT 'en_proceso'"
                    )
                if not e.get("tiene_com"):
                    cur.execute("ALTER TABLE envios ADD COLUMN comentario VARCHAR(255) NULL")
                # Cuenta que inició el envío. NULL en envíos previos a esta
                # columna; se usa en Usuarios -> «Envíos realizados».
                if not e.get("tiene_usr"):
                    cur.execute("ALTER TABLE envios ADD COLUMN usuario VARCHAR(150) NULL")
                    cur.execute("ALTER TABLE envios ADD INDEX idx_envios_usuario (usuario)")
                # Vínculo persistente: permite distinguir lotes programados de
                # manuales sin duplicarlos en la auditoría de la cuenta.
                if not e.get("tiene_prog"):
                    cur.execute("ALTER TABLE envios ADD COLUMN programado_id INT NULL")
                    cur.execute("ALTER TABLE envios ADD INDEX idx_envios_programado (programado_id)")
                if not e.get("tiene_reservo"):
                    cur.execute("ALTER TABLE envios ADD COLUMN reservo_lista_id INT NULL")
                cur.execute("SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                            " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='envios'"
                            " AND INDEX_NAME='idx_envios_reservo_lista'")
                if not (cur.fetchone() or {}).get("n"):
                    cur.execute("ALTER TABLE envios ADD INDEX idx_envios_reservo_lista (reservo_lista_id)")
                cur.execute("SELECT CHARACTER_MAXIMUM_LENGTH AS longitud FROM information_schema.COLUMNS"
                            " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='envios' AND COLUMN_NAME='base_datos'")
                longitud_base = (cur.fetchone() or {}).get("longitud")
                if longitud_base is not None and int(longitud_base) < 150:
                    cur.execute("ALTER TABLE envios MODIFY COLUMN base_datos VARCHAR(150) NULL")
                cur.execute("SELECT COUNT(*) AS n FROM information_schema.TABLES"
                            " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'log_envios'")
                if (cur.fetchone() or {}).get("n"):
                    _reconciliar_lotes_sin_conteos(cur)

            # (uno o varios, separados por coma). Se traspasa una vez.
            cur.execute("SELECT clave, valor FROM configuracion WHERE clave IN ('call_center_numero', 'call_center_numeros')")
            cc = {r["clave"]: (r["valor"] or "") for r in cur.fetchall()}
            if cc.get("call_center_numero") and not cc.get("call_center_numeros"):
                cur.execute(
                    "INSERT INTO configuracion (clave, valor) VALUES ('call_center_numeros', %s)"
                    " ON DUPLICATE KEY UPDATE valor = VALUES(valor)",
                    (cc["call_center_numero"],),
                )
            cur.execute("DELETE FROM configuracion WHERE clave = 'call_center_numero'")

            # Modelo multi-área: tablas `areas`,
            # `roles_area` y `usuario_area_roles`. Import
            # diferido porque servicio_especialidades importa este módulo.
            from snw.pacientes.servicio_areas import asegurar_tablas_areas, migrar_tablas_areas
            migrar_tablas_areas(cur)
            asegurar_tablas_areas(cur)

            # Rol global `supervisor`: acceso acotado a sus especialidades,
            # sin Estadísticas (igual que `usuario`).
            cur.execute(
                "SELECT COLUMN_TYPE AS t FROM information_schema.COLUMNS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'usuarios'"
                "   AND COLUMN_NAME = 'rol'"
            )
            if "'supervisor'" not in ((cur.fetchone() or {}).get("t") or ""):
                cur.execute(
                    "ALTER TABLE usuarios MODIFY COLUMN rol"
                    " ENUM('usuario','supervisor','administrador','desarrollador')"
                    " NOT NULL DEFAULT 'usuario'"
                )

            # Trazabilidad por área en el historial (NULL = fila legacy de las
            # tablas pacientes_dev/prod, anteriores al modelo).
            for _ht, _hidx in (("envios", "idx_envios_area"),
                               ("log_envios", "idx_log_area")):
                cur.execute(
                    "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s"
                    "   AND COLUMN_NAME IN ('especialidad_id', 'area_id', 'tabla_pacientes')",
                    (_ht,),
                )
                _tiene = {r["COLUMN_NAME"] for r in cur.fetchall()}
                if "especialidad_id" in _tiene and "area_id" not in _tiene:
                    cur.execute(f"ALTER TABLE {_ht} CHANGE COLUMN especialidad_id area_id INT NULL")
                    _tiene.discard("especialidad_id")
                    _tiene.add("area_id")
                if "area_id" not in _tiene:
                    cur.execute(f"ALTER TABLE {_ht} ADD COLUMN area_id INT NULL")
                if "tabla_pacientes" not in _tiene:
                    cur.execute(f"ALTER TABLE {_ht} ADD COLUMN tabla_pacientes VARCHAR(64) NULL")
                # Índices con el nombre viejo se renuevan (drop + add).
                for _viejo_idx in ("idx_envios_especialidad", "idx_log_especialidad"):
                    cur.execute(
                        "SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s",
                        (_ht, _viejo_idx),
                    )
                    if (cur.fetchone() or {}).get("n"):
                        cur.execute(f"ALTER TABLE {_ht} DROP INDEX {_viejo_idx}")
                cur.execute(
                    "SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND INDEX_NAME = %s",
                    (_ht, _hidx),
                )
                if not (cur.fetchone() or {}).get("n"):
                    cur.execute(f"ALTER TABLE {_ht} ADD INDEX {_hidx} (area_id)")
            cur.execute("SHOW INDEX FROM log_envios WHERE Key_name='idx_snw_contacto_enviado'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_snw_contacto_enviado"
                            " (numero_telefono, estado_envio, centro_codigo, envio_id)")
            # La cuota diaria consulta un solo emisor y un intervalo de fechas.
            cur.execute("SHOW INDEX FROM log_envios WHERE Key_name='idx_log_cupo_emisor_fecha'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_log_cupo_emisor_fecha"
                            " (wa_phone_id, estado_envio, fecha_hora)")
            # Búsqueda acotada de respuestas al contar clics en botones por
            # teléfono y fecha, también para registros previos sin ID de Meta.
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'log_envios'"
                " AND INDEX_NAME = 'idx_log_resp_tel_fecha'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_log_resp_tel_fecha"
                            " (numero_telefono, fecha_hora)")
            cur.execute(
                "SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='log_envios'"
                " AND INDEX_NAME='idx_log_wa_message_id'"
            )
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_log_wa_message_id"
                            " (whatsapp_message_id(191))")

            cur.execute("CREATE TABLE IF NOT EXISTS envios_simulaciones ("
                        " solicitud_id CHAR(36) PRIMARY KEY, usuario VARCHAR(150) NOT NULL,"
                        " envio_id INT NULL UNIQUE, datos_json MEDIUMTEXT NULL,"
                        " creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP"
                        ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
            cur.execute("SHOW COLUMNS FROM log_envios")
            columnas_precio = {fila["Field"] for fila in cur.fetchall()}
            for columna, tipo_sql in (("precio_unitario", "DECIMAL(18,8) NULL"),
                                      ("precio_moneda", "VARCHAR(8) NULL"),
                                      ("precio_categoria", "VARCHAR(20) NULL"),
                                      ("precio_tarifa_fecha", "DATE NULL"),
                                      ("cm_precio", "VARCHAR(12) NULL"),
                                      ("cm_categoria", "VARCHAR(32) NULL"),
                                      ("cm_fecha", "DATETIME NULL"),
                                      ("cm_prueba", "TINYINT NOT NULL DEFAULT 0"),
                                      ("cm_modificado", "TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)")):
                if columna not in columnas_precio:
                    cur.execute(f"ALTER TABLE log_envios ADD COLUMN {columna} {tipo_sql}")
            cur.execute("SHOW INDEX FROM log_envios WHERE Key_name='idx_cm_modificado'")
            if not cur.fetchone():
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_cm_modificado(cm_modificado,id)")
            cur.execute("SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='log_envios'"
                        " AND INDEX_NAME='idx_log_envio_destinatario'")
            if not (cur.fetchone() or {}).get("n"):
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_log_envio_destinatario"
                            " (envio_id, numero_telefono, id)")
            cur.execute("SELECT 1 FROM information_schema.STATISTICS"
                        " WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='log_envios'"
                        " AND INDEX_NAME='idx_log_paciente_base_plantilla' LIMIT 1")
            if not cur.fetchone():
                cur.execute("ALTER TABLE log_envios ADD INDEX idx_log_paciente_base_plantilla"
                            " (paciente_id, tabla_pacientes, plantilla_clave, id)")
            # Migración única: separar creación y aprobación por tipo de envío
            # sin quitar capacidades a las cuentas que ya las tenían. El
            # marcador evita volver a otorgar permisos que después se revoquen.
            cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE",
                        ("permisos_envios_v2",))
            if not cur.fetchone():
                cur.execute("SELECT usuario, rol, permisos FROM usuarios"
                            " WHERE rol NOT IN ('administrador', 'desarrollador')")
                for cuenta in cur.fetchall():
                    anteriores = cuenta.get("permisos") or ""
                    nuevos = _migrar_permisos_envios_legacy(anteriores, cuenta.get("rol"))
                    if nuevos != anteriores:
                        cur.execute("UPDATE usuarios SET permisos = %s WHERE usuario = %s",
                                    (nuevos, cuenta["usuario"]))
                cur.execute("INSERT INTO configuracion (clave, valor) VALUES (%s, '1')",
                            ("permisos_envios_v2",))

            # Mantiene el acceso histórico una sola vez. Después se puede
            # revocar cada acción sin que un reinicio vuelva a concederla.
            cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE",
                        ("permisos_acciones_v1",))
            if not cur.fetchone():
                cur.execute("SELECT usuario, rol, permisos FROM usuarios"
                            " WHERE rol NOT IN ('administrador', 'desarrollador')")
                for cuenta in cur.fetchall():
                    anteriores = cuenta.get("permisos") or ""
                    nuevos = _migrar_permisos_acciones_legacy(anteriores, cuenta.get("rol"))
                    if nuevos != anteriores:
                        cur.execute("UPDATE usuarios SET permisos = %s WHERE usuario = %s",
                                    (nuevos, cuenta["usuario"]))
                cur.execute("INSERT INTO configuracion (clave, valor) VALUES (%s, '1')",
                            ("permisos_acciones_v1",))

            # Estadísticas (y costos) son exclusivas de admin/dev: se retiran
            # esos permisos de las cuentas no privilegiadas que los tuvieran.
            cur.execute(
                "SELECT usuario, permisos FROM usuarios"
                " WHERE rol NOT IN ('administrador', 'desarrollador')"
            )
            for _u in cur.fetchall():
                _perms = [p for p in ((_u.get("permisos") or "").split(",")) if p]
                _recorte = [p for p in _perms if p not in ("estadisticas", "tarifas_editar")]
                if _recorte != _perms:
                    cur.execute("UPDATE usuarios SET permisos = %s WHERE usuario = %s",
                                (",".join(_recorte), _u["usuario"]))

            conn.commit()
    except Exception as e:
        log_error("asegurar_tabla_config", e)
    _config_cache = None
    _columnas_cache.clear()


# ---------------------------------------------------------------------------
# Cuentas de usuario
# ---------------------------------------------------------------------------
USUARIOS_JSON = BASE_DIR / "data" / "usuarios.json"

ROLES_USUARIO = ("usuario", "supervisor", "administrador", "desarrollador")
MAX_DESARROLLADORES = 4

# La página de Configuración es exclusiva del rol `desarrollador`:
#   - call_center:           gestionar las plantillas de call center y enviarlas a mano.
#   - call_center_registro:  ver el registro de respuestas de call center (número
#                            asignado, paciente) en la página de Historial.
PERMISOS_VALIDOS = (
    "pacientes", "mensajeria", "historial", "estadisticas",
    "plantillas_editar", "plantillas_eliminar", "csv_subir", "pacientes_ver_datos",
    "pacientes_vaciar",
    "envio_manual", "envio_manual_directo",
    "envio_programado", "envio_programado_directo", "tarifas_editar",
    "envios_decidir", "envios_cancelar",
    "call_center", "call_center_registro", "call_center_reintentar",
)
PERMISOS_BASICOS = ["mensajeria", "historial", "plantillas_editar"]

def _permisos_csv(permisos) -> str:
    if isinstance(permisos, str):
        items = [p.strip() for p in permisos.split(",")]
    else:
        items = list(permisos or [])
    vistos, out = set(), []
    for p in items:
        if p in PERMISOS_VALIDOS and p not in vistos:
            vistos.add(p)
            out.append(p)
    return ",".join(out)


def _sembrar_usuarios(cur) -> None:
    """Importa las cuentas históricas y desactiva credenciales predeterminadas."""
    from snw.seguridad.credenciales import HASHES_PREDETERMINADOS
    cur.execute("SELECT COUNT(*) AS n FROM usuarios")
    vacia = (cur.fetchone() or {}).get("n", 0) == 0

    if vacia:
        # Migración de instalaciones que usaban un archivo local.
        importados = []
        try:
            if USUARIOS_JSON.exists():
                datos = json.loads(USUARIOS_JSON.read_text(encoding="utf-8"))
                if isinstance(datos, list):
                    importados = datos
        except Exception as e:
            log_error("_sembrar_usuarios: usuarios.json ilegible", e)
        for u in importados:
            correo = str(u.get("usuario", "")).strip().lower()
            ch = str(u.get("clave_hash", "")).strip()
            if not correo or not ch:
                continue
            rol = u.get("rol") if u.get("rol") in ROLES_USUARIO else "usuario"
            cur.execute(
                "INSERT IGNORE INTO usuarios (usuario, nombre, rol, permisos, clave_hash)"
                " VALUES (%s, %s, %s, %s, %s)",
                (correo, (u.get("nombre") or correo.split("@")[0])[:150], rol,
                 _permisos_csv(u.get("permisos")), ch),
            )
        if importados and USUARIOS_JSON.exists():
            try:
                USUARIOS_JSON.rename(USUARIOS_JSON.with_suffix(".json.migrado"))
            except Exception as e:
                log_error("_sembrar_usuarios: no se pudo archivar usuarios.json", e)

    cur.execute("UPDATE usuarios SET activo=0, clave_hash='deshabilitada'"
                " WHERE clave_hash IN (%s,%s,%s)", HASHES_PREDETERMINADOS)


def _fila_usuario(row: dict) -> dict:
    return {
        "usuario": row["usuario"],
        "nombre": row.get("nombre") or "",
        "rol": row.get("rol") or "usuario",
        "permisos": [p for p in (row.get("permisos") or "").split(",") if p],
        "clave_hash": row.get("clave_hash") or "",
        "correo_recuperacion": (row.get("correo_recuperacion") or "").strip().lower(),
        "activo": bool(row.get("activo", 1)),
    }


_USUARIO_COLS = "usuario, nombre, rol, permisos, clave_hash, correo_recuperacion, activo"


def usuarios_listar() -> list[dict]:
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                f"SELECT {_USUARIO_COLS} FROM usuarios"
                " ORDER BY FIELD(rol,'desarrollador','administrador','usuario'), usuario"
            )
            return [_fila_usuario(r) for r in cur.fetchall()]
    except Exception as e:
        log_error("usuarios_listar", e)
        return []


def usuario_buscar(correo: str) -> dict | None:
    correo = (correo or "").strip().lower()
    if not correo:
        return None
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT {_USUARIO_COLS} FROM usuarios WHERE usuario = %s", (correo,))
            row = cur.fetchone()
            return _fila_usuario(row) if row else None
    except Exception as e:
        log_error("usuario_buscar", e)
        return None


def usuario_por_recuperacion(correo: str) -> dict | None:
    """Cuenta cuyo login ES ese correo, o que lo tiene como correo de
    recuperación. La coincidencia exacta de login tiene prioridad."""
    correo = (correo or "").strip().lower()
    if not correo:
        return None
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                f"SELECT {_USUARIO_COLS} FROM usuarios"
                " WHERE usuario = %s OR correo_recuperacion = %s"
                " ORDER BY (usuario = %s) DESC LIMIT 1",
                (correo, correo, correo),
            )
            row = cur.fetchone()
            return _fila_usuario(row) if row else None
    except Exception as e:
        log_error("usuario_por_recuperacion", e)
        return None


def usuario_set_correo_recuperacion(correo: str, correo_rec: str) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE usuarios SET correo_recuperacion = %s WHERE usuario = %s",
            ((correo_rec or "").strip().lower(), (correo or "").strip().lower()),
        )
        conn.commit()


def correo_en_uso(correo: str, excluir_usuario: str | None = None) -> bool:
    """True si `correo` ya es el usuario (login) o el correo de recuperación de
    OTRA cuenta (distinta de `excluir_usuario`)."""
    correo = (correo or "").strip().lower()
    excluir = (excluir_usuario or "").strip().lower()
    if not correo:
        return False
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM usuarios"
                " WHERE (usuario = %s OR correo_recuperacion = %s) AND usuario <> %s",
                (correo, correo, excluir),
            )
            return bool((cur.fetchone() or {}).get("n"))
    except Exception as e:
        log_error("correo_en_uso", e)
        return True  # ante la duda, bloquea (no queremos duplicar un correo)


# --- Auditoría de cuentas (trazabilidad de acciones de admin/dev) ----------

def auditoria_registrar(actor: str, accion: str, objetivo: str, detalle: str = "") -> None:
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO usuarios_auditoria (actor, accion, objetivo, detalle)"
                " VALUES (%s, %s, %s, %s)",
                ((actor or "").strip().lower(), str(accion or "")[:120],
                 (objetivo or "").strip().lower(), (detalle or "")[:500]),
            )
            conn.commit()
    except Exception as e:
        log_error("auditoria_registrar", e)


def auditoria_listar(valor: str | None = None, limite: int = 200, campo: str = "actor") -> list[dict]:
    """`campo`: sobre qué columna filtrar `valor` — "actor" (qué hizo esta
    cuenta, el comportamiento por defecto) u "objetivo" (qué le hicieron a
    esta cuenta). `campo` no viene del cliente, así que es seguro interpolarlo
    en el SQL (solo hay estos dos valores posibles)."""
    columna = "actor" if campo == "actor" else "objetivo"
    try:
        with conectar() as conn, conn.cursor() as cur:
            if valor:
                cur.execute(
                    f"SELECT fecha_hora, actor, accion, objetivo, detalle FROM usuarios_auditoria"
                    f" WHERE {columna} = %s ORDER BY id DESC LIMIT %s",
                    ((valor or "").strip().lower(), limite),
                )
            else:
                cur.execute(
                    "SELECT fecha_hora, actor, accion, objetivo, detalle FROM usuarios_auditoria"
                    " ORDER BY id DESC LIMIT %s",
                    (limite,),
                )
            return cur.fetchall()
    except Exception as e:
        log_error("auditoria_listar", e)
        return []


def contar_desarrolladores(excluir: str | None = None) -> int:
    try:
        with conectar() as conn, conn.cursor() as cur:
            if excluir:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM usuarios WHERE rol = 'desarrollador' AND usuario <> %s",
                    ((excluir or "").strip().lower(),),
                )
            else:
                cur.execute("SELECT COUNT(*) AS n FROM usuarios WHERE rol = 'desarrollador'")
            return int((cur.fetchone() or {}).get("n", 0))
    except Exception as e:
        log_error("contar_desarrolladores", e)
        return MAX_DESARROLLADORES  # ante la duda, bloquea nuevas promociones


def usuario_crear(correo: str, nombre: str, rol: str, permisos, clave_hash: str) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO usuarios (usuario, nombre, rol, permisos, clave_hash)"
            " VALUES (%s, %s, %s, %s, %s)",
            ((correo or "").strip().lower(), (nombre or "")[:150],
             rol if rol in ROLES_USUARIO else "usuario", _permisos_csv(permisos), clave_hash),
        )
        conn.commit()


def usuario_actualizar(correo: str, *, nombre: str | None = None,
                       rol: str | None = None, permisos=None,
                       activo: bool | None = None) -> None:
    sets, params = [], []
    if nombre is not None:
        sets.append("nombre = %s")
        params.append(nombre[:150])
    if rol is not None and rol in ROLES_USUARIO:
        sets.append("rol = %s")
        params.append(rol)
    if permisos is not None:
        sets.append("permisos = %s")
        params.append(_permisos_csv(permisos))
    if activo is not None:
        sets.append("activo = %s")
        params.append(1 if activo else 0)
    if not sets:
        return
    params.append((correo or "").strip().lower())
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE usuarios SET {', '.join(sets)} WHERE usuario = %s", params)
        conn.commit()


def usuario_cambiar_clave(correo: str, clave_hash: str) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE usuarios SET clave_hash = %s WHERE usuario = %s",
            (clave_hash, (correo or "").strip().lower()),
        )
        conn.commit()


def usuario_borrar(correo: str) -> None:
    correo = (correo or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM usuarios WHERE usuario = %s", (correo,))
        fila = cur.fetchone()
        cur.execute("DELETE FROM usuarios WHERE usuario = %s", (correo,))
        cur.execute("DELETE FROM password_resets WHERE usuario = %s", (correo,))
        if fila:
            # Limpia los roles de área de la cuenta eliminada.
            try:
                cur.execute("DELETE FROM usuario_area_roles WHERE usuario_id = %s",
                            (int(fila["id"]),))
            except Exception as e:
                log_error("usuario_borrar: roles de especialidad", e)
        conn.commit()


# --- Restablecimiento de contraseña ("Olvidé mi contraseña") ---------------

def reset_crear(token: str, correo: str, horas: int = 2) -> None:
    correo = (correo or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        # Un solo enlace activo por cuenta: anula los anteriores.
        cur.execute("UPDATE password_resets SET usado = 1 WHERE usuario = %s AND usado = 0", (correo,))
        cur.execute(
            "INSERT INTO password_resets (token, usuario, expira)"
            " VALUES (%s, %s, DATE_ADD(NOW(), INTERVAL %s HOUR))",
            (token, correo, int(horas)),
        )
        conn.commit()


def reset_estado(token: str) -> dict:
    """{'estado': 'ok'|'no_existe'|'usado'|'expirado', 'usuario': <correo>}."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT usuario, usado, (expira <= NOW()) AS venc"
                " FROM password_resets WHERE token = %s",
                (token,),
            )
            row = cur.fetchone()
    except Exception as e:
        log_error("reset_estado", e)
        return {"estado": "no_existe"}
    if not row:
        return {"estado": "no_existe"}
    if row.get("usado"):
        return {"estado": "usado", "usuario": row["usuario"]}
    if row.get("venc"):
        return {"estado": "expirado", "usuario": row["usuario"]}
    return {"estado": "ok", "usuario": row["usuario"]}


def reset_consumir(token: str) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("UPDATE password_resets SET usado = 1 WHERE token = %s", (token,))
        conn.commit()


# --- Invitaciones para crear cuenta -----------------------------------------

def invite_crear(token: str, correo: str, invitado_por: str = "", horas: int = 48) -> None:
    correo = (correo or "").strip().lower()
    with conectar() as conn, conn.cursor() as cur:
        # Un solo enlace activo por correo: anula los anteriores.
        cur.execute("UPDATE account_invites SET usado = 1 WHERE correo = %s AND usado = 0", (correo,))
        cur.execute(
            "INSERT INTO account_invites (token, correo, invitado_por, expira)"
            " VALUES (%s, %s, %s, DATE_ADD(NOW(), INTERVAL %s HOUR))",
            (token, correo, (invitado_por or "").strip().lower(), int(horas)),
        )
        conn.commit()


def invite_estado(token: str) -> dict:
    """{'estado': 'ok'|'no_existe'|'usado'|'expirado', 'correo': <correo>, 'invitado_por': <correo>}."""
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT correo, invitado_por, usado, (expira <= NOW()) AS venc"
                " FROM account_invites WHERE token = %s",
                (token,),
            )
            row = cur.fetchone()
    except Exception as e:
        log_error("invite_estado", e)
        return {"estado": "no_existe"}
    if not row:
        return {"estado": "no_existe"}
    if row.get("usado"):
        return {"estado": "usado", "correo": row["correo"], "invitado_por": row.get("invitado_por") or ""}
    if row.get("venc"):
        return {"estado": "expirado", "correo": row["correo"], "invitado_por": row.get("invitado_por") or ""}
    return {"estado": "ok", "correo": row["correo"], "invitado_por": row.get("invitado_por") or ""}


def invite_consumir(token: str) -> None:
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("UPDATE account_invites SET usado = 1 WHERE token = %s", (token,))
        conn.commit()


def _cargar_config() -> tuple[dict, bool]:
    """Devuelve (valores, ok). ok=False si no se pudo leer la tabla (BD caída),
    para no cachear valores por defecto de forma permanente."""
    valores = dict(CONFIG_DEFAULTS)
    try:
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT clave, valor FROM configuracion")
            migrados = False
            for row in cur.fetchall():
                clave = row["clave"]
                if clave in ("clinimetrics_token", "clinimetrics_config"):
                    continue  # Solo las lee el servicio financiero con su propia autorización.
                valor = "" if row["valor"] is None else row["valor"]
                if clave in ("smtp_pass", "wa_token", "wa_verify_token", "wa_app_secret", "gemini_api_key") \
                        and valor.startswith(("dpapi:", "fernet-v1:")):
                    try:
                        descifrado = leer_credencial_antigua(valor)
                    except Exception:
                        # Nunca enviar el texto cifrado como credencial literal.
                        log_error(f"_cargar_config: vuelve a ingresar {clave} desde Configuración")
                        valor = ""
                    else:
                        cur.execute("UPDATE configuracion SET valor = %s WHERE clave = %s AND valor = %s",
                                    (descifrado, clave, valor))
                        valor = descifrado
                        migrados = True
                valores[clave] = valor
            if migrados:
                conn.commit()
        return valores, True
    except Exception as e:
        # 1146 = la tabla no existe todavía (primer arranque): se usan los
        # valores por defecto y asegurar_tabla_config() la creará enseguida.
        if getattr(e, "args", [None])[0] != 1146:
            log_error("_cargar_config (se usan los valores por defecto)", e)
        return valores, False


def config_all(*, refresh: bool = False) -> dict:
    global _config_cache, _config_cache_cargado
    if _config_cache is None or (refresh and time.monotonic() - _config_cache_cargado >= 1):
        valores, ok = _cargar_config()
        # Solo se cachea una lectura real; si la BD falló se reintenta luego.
        if ok:
            _config_cache = valores
            _config_cache_cargado = time.monotonic()
        elif refresh:
            # No devolver datos antiguos si se pidió revalidar un canal retirado.
            raise RuntimeError("No se pudo actualizar la configuración")
        return dict(valores)
    return dict(_config_cache)


def config_get(clave: str, default: str = "") -> str:
    return config_all().get(clave, default)


def config_set(cambios: dict) -> None:
    """Upsert de una o varias claves en la tabla `configuracion`."""
    global _config_cache
    with conectar() as conn, conn.cursor() as cur:
        for clave, valor in cambios.items():
            cur.execute(
                "INSERT INTO configuracion (clave, valor) VALUES (%s, %s)"
                " ON DUPLICATE KEY UPDATE valor = VALUES(valor)",
                (clave, "" if valor is None else str(valor)),
            )
        conn.commit()
    _config_cache = None


def agregar_numero_prueba_ambos(numero: str) -> dict[str, bool]:
    """Autoriza el número en desarrollo y producción en una sola transacción."""
    global _config_cache
    numero = normalizar_telefono(numero)
    if numero is None:
        raise ValueError("Número de prueba inválido")
    agregados = {}
    with conectar() as conn, conn.cursor() as cur:
        for clave, ambiente in (("numeros_prueba_dev", "desarrollo"),
                                ("numeros_prueba_prod", "produccion")):
            cur.execute(
                "INSERT INTO configuracion (clave, valor) VALUES (%s, '')"
                " ON DUPLICATE KEY UPDATE valor = valor", (clave,))
            cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (clave,))
            fila = cur.fetchone() or {}
            numeros = [n.strip() for n in (fila.get("valor") or "").split(",") if n.strip()]
            agregado = not any(normalizar_telefono(n) == numero for n in numeros)
            if agregado:
                numeros.append(numero)
                cur.execute("UPDATE configuracion SET valor = %s WHERE clave = %s",
                            (",".join(numeros), clave))
            agregados[ambiente] = agregado
        conn.commit()
    _config_cache = None
    return agregados


def quitar_numero_prueba_ambos(numero: str) -> dict[str, bool]:
    """Retira el número de ambas listas sin eliminar el paciente."""
    global _config_cache
    numero = normalizar_telefono(numero)
    if numero is None:
        raise ValueError("Número de prueba inválido")
    quitados = {}
    with conectar() as conn, conn.cursor() as cur:
        for clave, ambiente in (("numeros_prueba_dev", "desarrollo"),
                                ("numeros_prueba_prod", "produccion")):
            cur.execute(
                "INSERT INTO configuracion (clave, valor) VALUES (%s, '')"
                " ON DUPLICATE KEY UPDATE valor = valor", (clave,))
            cur.execute("SELECT valor FROM configuracion WHERE clave = %s FOR UPDATE", (clave,))
            fila = cur.fetchone() or {}
            numeros = [n.strip() for n in (fila.get("valor") or "").split(",") if n.strip()]
            restantes = [n for n in numeros if normalizar_telefono(n) != numero]
            quitado = len(restantes) != len(numeros)
            if quitado:
                cur.execute("UPDATE configuracion SET valor = %s WHERE clave = %s",
                            (",".join(restantes), clave))
            quitados[ambiente] = quitado
        conn.commit()
    _config_cache = None
    return quitados


def entorno_valido(entorno: str | None = None) -> str:
    ent = (entorno or config_get("entorno", "desarrollo")).strip().lower()
    if ent not in AMBIENTES:
        raise ValueError(f"Entorno desconocido: '{ent}'")
    return ent


def tabla_pacientes(entorno: str | None = None) -> str:
    """Nombre de la tabla de pacientes según el entorno (una única base)."""
    return TABLAS_PACIENTES[entorno_valido(entorno)]


def conectar(entorno: str | None = None):
    return pymysql.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PUERTO", "3306")),
        user=os.getenv("DB_USUARIO", "root"),
        password=os.getenv("DB_CONTRASENA", ""),
        database=os.getenv("DB_NOMBRE", "snw_base"),
        charset="utf8mb4",
        cursorclass=CursorMedido,
    )


# Solo para consultas cortas sin GET_LOCK, tablas temporales ni variables de sesión.
# Los procesos con bloqueos nominales conservan su conexión independiente.
_pool = None


def configurar_pool(cfg):
    global _pool
    n = limites.valor(cfg, "mysql_pool")
    if n and _pool is None:
        _pool = queue.LifoQueue(n)
        for _ in range(n):
            _pool.put_nowait(None)


@contextmanager
def conectar_rapido(entorno=None):
    if _pool is None:
        with conectar(entorno) as conn:
            yield conn
        return
    try:
        conn = _pool.get(timeout=10)
    except queue.Empty:
        raise pymysql.err.OperationalError(1205, "Pool de consultas rápidas ocupado")
    try:
        if conn is None:
            conn = conectar(entorno)
        else:
            conn.ping(reconnect=True)
        yield conn
        conn.rollback()
    except BaseException:
        if conn is not None and conn.open:
            conn.close()
        conn = None
        raise
    finally:
        _pool.put_nowait(conn)


def nombre_base(entorno: str | None = None) -> str:
    # Identificador de entorno usado como 'base_datos' en envios y config:
    # devuelve la tabla de pacientes ('pacientes_dev' / 'pacientes_prod'),
    # que es lo que permite al frontend distinguir desarrollo de producción.
    return tabla_pacientes(entorno)


_columnas_cache: dict = {}


def columnas_tabla(tabla: str, entorno: str | None = None) -> set:
    """Devuelve el conjunto de columnas reales de una tabla (con caché).

    Permite que el backend se adapte a bases con esquema mínimo, evitando
    fallos al referenciar columnas que no existen.
    """
    clave = f"{entorno_valido(entorno)}:{tabla}"
    if clave not in _columnas_cache:
        try:
            with conectar(entorno) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT COLUMN_NAME FROM information_schema.COLUMNS"
                    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
                    (tabla,),
                )
                cols = {f["COLUMN_NAME"] for f in cur.fetchall()}
            # Solo se cachea un resultado real. Si la consulta falla (BD caída)
            # o la tabla aún no existe, se reintenta en la próxima llamada en
            # vez de dejar la caché envenenada con un conjunto vacío.
            if cols:
                _columnas_cache[clave] = cols
            return cols
        except Exception as e:
            log_error(f"columnas_tabla({tabla!r}, {entorno!r})", e)
            return set()
    return _columnas_cache[clave]


def columna_existe(tabla: str, columna: str, entorno: str | None = None) -> bool:
    """Devuelve True si la columna existe en la tabla (cacheado)."""
    return columna in columnas_tabla(tabla, entorno)
