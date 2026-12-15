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
