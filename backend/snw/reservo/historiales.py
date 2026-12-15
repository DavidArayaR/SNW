"""HTTP y caché de autores de citas para el trabajador de Extras."""
import asyncio
from email.utils import parsedate_to_datetime
import re
import time

import httpx

from snw.rendimiento import medir
from snw.infraestructura.rendimiento import valor
from snw.reservo import reservo_pacientes as rp


def espera_http(valor, intento):
    try:
        return max(1, int(valor))
    except (ValueError, TypeError):
        try:
            return max(1, parsedate_to_datetime(valor).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, AttributeError):
            return 2 ** intento


class ClienteHistoriales:
    def __init__(self, token, cfg, *, transport=None):
        if not token:
            raise rp.ReservoError("Falta el token API de Reservo para esta clínica.")
        self.concurrencia = valor(cfg, "reservo_citas_concurrencia")
        self.ritmo = valor(cfg, "reservo_citas_por_segundo")
        self.dias = valor(cfg, "reservo_citas_cache_dias")
        self.huella = rp._huella_token(token)
        self.lote = valor(cfg, "reservo_citas_lote")
        self.guardado = valor(cfg, "reservo_citas_guardado_s")
        self.max_reintentos = valor(cfg, "reservo_citas_reintentos")
        self.cupos = asyncio.Semaphore(self.concurrencia)
        self.turno = asyncio.Lock()
        self.intervalo = 1 / self.ritmo
        self.siguiente = 0
        self.pausa = 0
        self.solicitudes = self.aciertos = self.reintentos = 0
        self.http = httpx.AsyncClient(
            base_url=rp.API_BASE, headers={"Authorization": f"Token {token}", "Accept": "application/json"},
            timeout=rp.TIMEOUT_SEGUNDOS, follow_redirects=False, transport=transport,
            limits=httpx.Limits(max_connections=self.concurrencia, max_keepalive_connections=self.concurrencia))

    async def _turno(self):
        async with self.turno:
            while True:
                demora = max(self.siguiente, self.pausa) - time.monotonic()
                if demora <= 0:
                    break
                if demora > 30:
                    raise rp.ReservoError("Reservo pidió una pausa antes de continuar.", status_code=429)
                await asyncio.sleep(demora)
            self.siguiente = time.monotonic() + self.intervalo
            self.solicitudes += 1

    async def consultar_pagina(self, ruta, parametros):
        if not re.fullmatch(r"citas/(?:[a-zA-Z0-9_-]+/historial/)?", ruta):
            raise rp.ReservoError("Ruta de citas no válida.")
        for intento in range(self.max_reintentos + 1):
            try:
                async with self.cupos:
                    await self._turno()
                    with medir("reservo") as datos:
                        resp = await self.http.get(ruta, params=parametros)
                        datos["http"] = resp.status_code
            except httpx.RequestError as exc:
                if intento == self.max_reintentos:
                    raise rp.ReservoError("No se pudo conectar con Reservo.") from exc
                self.reintentos += 1
                await asyncio.sleep(2 ** intento)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                espera = espera_http(resp.headers.get("Retry-After", ""), intento)
                if resp.status_code == 429:
                    self.intervalo = min(self.intervalo * 2, 5)
                if resp.status_code == 429 or espera > 30:
                    self.pausa = max(self.pausa, time.monotonic() + espera)
                if intento < self.max_reintentos and espera <= 30:
                    self.reintentos += 1
                    await asyncio.sleep(espera)
                    continue
            elif resp.is_success:
                self.intervalo = max(1 / self.ritmo, self.intervalo * 0.98)
            return rp.validar_respuesta_pagina(resp)


def configurar(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS reservo_autores_cache (
        clinica VARCHAR(8) NOT NULL, token_hash CHAR(64) CHARACTER SET ascii NOT NULL,
        cita_hash CHAR(64) CHARACTER SET ascii NOT NULL,
        autor VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
        verificado DATETIME NOT NULL, vence DATETIME NOT NULL,
        PRIMARY KEY (clinica,token_hash,cita_hash), INDEX idx_vence (vence)
    ) ENGINE=InnoDB""")
    cur.execute("SHOW COLUMNS FROM reservo_exportaciones_usuario LIKE 'actualizar_cache'")
    if not cur.fetchone():
        cur.execute("ALTER TABLE reservo_exportaciones_usuario ADD actualizar_cache TINYINT NOT NULL DEFAULT 0")


def leer(cur, cliente, job, marcas):
    # El directorio necesita también las ediciones posteriores a la creación.
    if not cliente.dias or job.get("actualizar_cache") or not job["autor"] or not marcas:
        return {}
    parametros = ",".join(["%s"] * len(marcas))
    cur.execute("SELECT cita_hash,autor FROM reservo_autores_cache WHERE clinica=%s AND token_hash=%s"
                " AND vence>UTC_TIMESTAMP() AND verificado>TIMESTAMPADD(DAY,-%s,UTC_TIMESTAMP())"
                f" AND cita_hash IN ({parametros})", (job["clinica"], cliente.huella, cliente.dias, *marcas))
    return {fila["cita_hash"]: fila["autor"] for fila in cur.fetchall()}


def guardar(cur, cliente, job, resultados):
    if not cliente.dias or not resultados:
        return
    # Una actualización sin creador verificable invalida la asociación anterior.
    ausentes = [marca for marca, autor in resultados.items() if not autor]
    if ausentes:
        parametros = ",".join(["%s"] * len(ausentes))
        cur.execute("DELETE FROM reservo_autores_cache WHERE clinica=%s AND token_hash=%s"
                    f" AND cita_hash IN ({parametros})", (job["clinica"], cliente.huella, *ausentes))
    filas = [(job["clinica"], cliente.huella, marca, autor, cliente.dias)
             for marca, autor in resultados.items() if autor]
    if filas:
        cur.executemany("INSERT INTO reservo_autores_cache"
                        " (clinica,token_hash,cita_hash,autor,verificado,vence)"
                        " VALUES (%s,%s,%s,%s,UTC_TIMESTAMP(),TIMESTAMPADD(DAY,%s,UTC_TIMESTAMP()))"
                        " ON DUPLICATE KEY UPDATE autor=VALUES(autor),verificado=VALUES(verificado),vence=VALUES(vence)",
                        filas)
