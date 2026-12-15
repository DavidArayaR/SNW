"""Métricas agregadas por proceso. Nunca se imprimen SQL, URL ni parámetros."""
import asyncio
from collections import Counter
from contextlib import contextmanager
import json
import os
import sys
import threading
import time

import pymysql

try:
    import psutil
except ImportError:
    psutil = None

_lock = threading.Lock()
_totales = Counter()
_inicio = time.monotonic()
_cpu = time.process_time()


def _tiempos_procesos():
    # Solo nombre del ejecutable y tiempo de CPU, nunca argumentos ni entorno.
    tiempos = {}
    try:
        for proceso in psutil.process_iter(["pid", "create_time", "name", "cpu_times"]):
            datos = proceso.info
            cpu = datos["cpu_times"]
            if cpu and datos["pid"]:
                clave = (datos["pid"], datos["create_time"], datos["name"] or "?")
                tiempos[clave] = cpu.user + cpu.system
    except (psutil.Error, OSError, RuntimeError):
        return {}
    return tiempos


def _registrar_saturacion(uso, anteriores, intervalo):
    try:
        from db import log_error
        actuales = _tiempos_procesos()
        consumos = sorted(((t - anteriores[k], k[0], k[2]) for k, t in actuales.items()
                           if k in anteriores and t > anteriores[k]), reverse=True)
        detalle = ", ".join(f"{nombre!r} (PID {pid}) {delta / intervalo:.1%}"
                            for delta, pid, nombre in consumos[:3])
        log_error(f"CPU alta durante envío masivo ({uso:.0%}). Máximo 1 destinatario/s por proceso. "
                  f"Procesos locales por porcentaje de CPU total: {detalle or 'sin muestra disponible'}",
                  tipo_archivo="CPU_alta")
    except Exception:
        # Una incidencia del monitor o del disco no debe abortar la campaña.
        print("[SNW] CPU alta durante envío masivo. No se pudo guardar el diagnóstico.", flush=True)


class FrenoMasivo:
    """Comparte las muestras del equipo entre hilos sin dormir bajo el cerrojo."""

    def __init__(self):
        self.lock = threading.Lock()
        self.muestra = None
        self.instante = None
        self.altas = 0
        self.limitado = False
        self.proximo = 0.0
        self.procesos = {}
        self.siguiente_log = 0.0

    def espera(self):
        if psutil is None:
            return 0.0
        with self.lock:
            ahora = time.monotonic()
            if self.instante is None or ahora - self.instante >= 2:
                anterior = self.muestra
                if self.instante is None or ahora - self.instante > 10:
                    anterior = None
                    self.altas = 0
                    self.limitado = False
                self.instante = ahora
                try:
                    cpu = psutil.cpu_times()
                except (OSError, psutil.Error, NotImplementedError):
                    self.muestra = None
                    self.limitado = False
                    self.altas = 0
                    return 0.0
                # Linux ya incluye guest y guest_nice en user y nice.
                total = sum(cpu) - getattr(cpu, "guest", 0) - getattr(cpu, "guest_nice", 0)
                inactivo = cpu.idle + getattr(cpu, "iowait", 0)
                self.muestra = (total, inactivo)
                if anterior and total > anterior[0]:
                    uso = 1 - (inactivo - anterior[1]) / (total - anterior[0])
                    self.altas = self.altas + 1 if uso >= 0.90 else 0
                    previo = self.limitado
                    if self.altas >= 2:
                        self.limitado = True
                    elif uso < 0.75:
                        self.limitado = False
                    if not previo and self.altas == 1 and ahora >= self.siguiente_log:
                        self.procesos = _tiempos_procesos()
                    if self.limitado and not previo and ahora >= self.siguiente_log:
                        self.siguiente_log = ahora + 300
                        _registrar_saturacion(uso, self.procesos, total - anterior[0])
                    if previo != self.limitado:
                        modo = "máximo 1 destinatario/s por proceso" if self.limitado else "ritmo normal"
                        print(f"[SNW] CPU del servidor {uso:.0%}. Envíos masivos a {modo}", flush=True)
            if not self.limitado:
                return 0.0
            if ahora < self.proximo:
                return self.proximo - ahora
            self.proximo = ahora + 1
            return 0.0


freno_masivo = FrenoMasivo()


@contextmanager
def medir(tipo):
    inicio = time.perf_counter()
    datos = {}
    try:
        yield datos
    except Exception as exc:
        datos["error"] = True
        if isinstance(exc, pymysql.err.OperationalError) and exc.args and exc.args[0] in (1205, 1213):
            datos["bloqueo"] = exc.args[0]
        raise
    finally:
        ms = (time.perf_counter() - inicio) * 1000
        with _lock:
            _totales[tipo] += 1
            _totales[tipo + "_ms"] += ms
            _totales[tipo + "_max_ms"] = max(_totales[tipo + "_max_ms"], ms)
            if datos.get("error") or datos.get("http", 0) >= 400:
                _totales[tipo + "_errores"] += 1
            if datos.get("http") == 429:
                _totales[tipo + "_429"] += 1
            if datos.get("bloqueo"):
                _totales[f"mysql_{datos['bloqueo']}"] += 1
            if tipo.startswith("sql_") and (ms >= 500 or datos.get("bloqueo")):
                frame = sys._getframe(2)
                while frame and ("pymysql" in frame.f_code.co_filename or frame.f_code.co_filename == __file__):
                    frame = frame.f_back
                if frame:
                    _totales[f"sql_lenta_{os.path.basename(frame.f_code.co_filename)}_{frame.f_lineno}"] += 1


@contextmanager
def procesamiento(tipo):
    inicio = time.monotonic()
    try:
        yield
    finally:
        print(f"[RENDIMIENTO] proceso={tipo} duración_s={time.monotonic() - inicio:.2f}", flush=True)


class CursorMedido(pymysql.cursors.DictCursor):
    def _query(self, q):
        lectura = q.lstrip()[:6].upper() in ("SELECT", b"SELECT")
        with medir("sql_lectura" if lectura else "sql_otras"):
            return super()._query(q)


def resumen():
    global _inicio, _cpu, _totales
    with _lock:
        ahora, cpu = time.monotonic(), time.process_time()
        segundos = max(ahora - _inicio, 0.001)
        datos, _totales = _totales, Counter()
        uso = 100 * (cpu - _cpu) / segundos
        _inicio, _cpu = ahora, cpu
    if not datos:
        return
    for tipo in ("meta", "reservo", "sql_lectura", "sql_otras"):
        if datos[tipo]:
            datos[tipo + "_por_s"] = datos[tipo] / segundos
            datos[tipo + "_media_ms"] = datos.pop(tipo + "_ms") / datos[tipo]
    datos["cpu_pct_por_nucleo"] = uso
    datos["segundos"] = segundos
    datos["pid"] = os.getpid()
    if psutil:
        datos["rss_mb"] = psutil.Process().memory_info().rss / 1048576
    print("[RENDIMIENTO]", json.dumps({k: round(v, 2) for k, v in datos.items()}), flush=True)


async def loop_metricas():
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(resumen)
        except Exception as exc:
            print("[RENDIMIENTO] Falló la medición", type(exc).__name__, flush=True)
