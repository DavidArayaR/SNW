"""Propaga estados de envío entre las bases elegidas."""

import asyncio
import datetime as dt
import json
import re
from contextlib import contextmanager
from zoneinfo import ZoneInfo

from db import accion_de_error, conectar, log_error
from snw.mensajeria.reservas_programadas import telefono_sql
from snw.pacientes.servicio_areas import tabla_valida

_CHILE = ZoneInfo("America/Santiago")
_HORA_DIARIA = dt.time(23, 59)
_PAUSA_SEGUNDOS = 60
_CLINICAS = {"SMPT": "SMPT", "MS": "MS", "MVYS": "MVYS", "VYS": "MVYS", "VS": "MVYS"}


@contextmanager
def bloquear(cur):
    """Evita ejecutar sincronizaciones manuales y automáticas superpuestas."""
    clave = "snw-sincronizar-estados-pacientes"
    cur.execute("SELECT GET_LOCK(%s, 0) AS tomado", (clave,))
    tomado = bool(cur.fetchone()["tomado"])
    try:
        yield tomado
    finally:
        if tomado:
            cur.execute("SELECT RELEASE_LOCK(%s)", (clave,))


def segundos_de_espera(cur) -> int:
    """Usa la última confirmación, compartida entre todas las instancias."""
    cur.execute(
        "SELECT TIMESTAMPDIFF(SECOND, UTC_TIMESTAMP(), DATE_ADD(creado, INTERVAL %s SECOND)) AS segundos"
        " FROM pacientes_sincronizaciones ORDER BY creado DESC LIMIT 1",
        (_PAUSA_SEGUNDOS,),
    )
    return max(0, int((cur.fetchone() or {}).get("segundos") or 0))


def propagar_enviados(cur, bases: list[tuple[str, int | None]]) -> dict[tuple[str, int | None], dict]:
    """Toma los enviados de todas las bases antes de modificar cualquiera."""
    cur.execute(
        "CREATE TEMPORARY TABLE tmp_sincronizar_enviados ("
        " telefono CHAR(12) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci PRIMARY KEY"
        ") ENGINE=InnoDB"
    )
    telefono = telefono_sql("p.telefono")
    try:
        for tabla, lista_id in bases:
            if not tabla_valida(tabla) and (tabla != "reservo_lista_pacientes" or lista_id is None):
                raise ValueError("Tabla de pacientes inválida.")
            filtro = " AND p.lista_id=%s" if lista_id is not None else ""
            args = (lista_id,) if lista_id is not None else ()
            cur.execute(
                "INSERT IGNORE INTO tmp_sincronizar_enviados (telefono)"
                f" SELECT {telefono} FROM `{tabla}` p"
                f" WHERE p.estado='enviado'{filtro} AND ({telefono}) REGEXP '^[+]569[0-9]{{8}}$'",
                args,
            )

        actualizados = {}
        for tabla, lista_id in bases:
            filtro = " AND p.lista_id=%s" if lista_id is not None else ""
            args = (lista_id,) if lista_id is not None else ()
            cur.execute(
                f"UPDATE `{tabla}` p JOIN tmp_sincronizar_enviados e"
                f" ON e.telefono=CONVERT(({telefono}) USING utf8mb4) COLLATE utf8mb4_unicode_ci"
                f" SET p.estado='enviado' WHERE COALESCE(NULLIF(p.estado,''),'pendiente')='pendiente'{filtro}",
                args,
            )
            cantidad = cur.rowcount
            cur.execute(
                "SELECT COALESCE(SUM(COALESCE(NULLIF(p.estado,''),'pendiente')='pendiente'),0) AS pendientes,"
                " COALESCE(SUM(p.estado='enviado'),0) AS enviados"
                f" FROM `{tabla}` p WHERE 1=1{filtro}",
                args,
            )
            despues = {estado: int(total) for estado, total in cur.fetchone().items()}
            # Solo se promueven pendientes a enviados. Reconstruir el antes
            # con las filas modificadas evita una segunda lectura de la base.
            actualizados[(tabla, lista_id)] = {
                "actualizados": cantidad,
                "antes": {"pendientes": despues["pendientes"] + cantidad,
                          "enviados": despues["enviados"] - cantidad},
                "despues": despues,
            }
        return actualizados
    finally:
        cur.execute("DROP TEMPORARY TABLE tmp_sincronizar_enviados")


def registrar_historial(cur, bases: list[dict], fecha_automatica: dt.date | None = None,
                        *, finalizada: bool = True) -> None:
    cur.execute(
        "INSERT INTO pacientes_sincronizaciones (creado, bases) VALUES (UTC_TIMESTAMP(), %s)",
        (json.dumps(bases, ensure_ascii=False),),
    )
    if fecha_automatica is not None:
        cur.execute(
            "INSERT INTO pacientes_sincronizaciones_diarias (fecha, sincronizacion_id, finalizada)"
            " VALUES (%s, %s, %s)",
            (fecha_automatica, cur.lastrowid, finalizada),
        )


def listar_historial(cur, pagina: int, limite: int) -> dict:
    cur.execute(
        "SELECT h.id, h.creado, h.bases, d.fecha AS fecha_automatica, d.finalizada"
        " FROM pacientes_sincronizaciones h"
        " LEFT JOIN pacientes_sincronizaciones_diarias d ON d.sincronizacion_id=h.id"
        " ORDER BY h.id DESC LIMIT %s OFFSET %s",
        (limite + 1, (pagina - 1) * limite),
    )
    filas = cur.fetchall()
    items = []
    for fila in filas[:limite]:
        bases = json.loads(fila["bases"])
        items.append({"id": fila["id"], "fecha": fila["creado"].isoformat() + "Z",
                      "fecha_automatica": fila["fecha_automatica"],
                      "en_curso": fila["finalizada"] == 0,
                      "bases": bases, "actualizados": sum(base["actualizados"] for base in bases)})
    return {"items": items, "hay_siguiente": len(filas) > limite}


def _clinica_base(codigo: str | None, nombre: str, tabla: str) -> str | None:
    if codigo and codigo.strip():
        return _CLINICAS.get(codigo.strip().upper())
    # Los nombres y tablas físicas pueden tener el prefijo pacientes_.
    codigos = set()
    for valor in (nombre, tabla):
        prefijo = re.match(r"^(?:pacientes[ _-]+)?(SMPT|MVYS|VYS|VS|MS)(?=$|[ _-])",
                           valor.strip(), re.IGNORECASE)
        if prefijo:
            codigos.add(_CLINICAS[prefijo[1].upper()])
    return codigos.pop() if len(codigos) == 1 else None


def _bases_por_clinica(cur, *, manual=False) -> dict:
    cur.execute(
        "SELECT TABLE_NAME AS tabla FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()"
        " AND COLUMN_NAME IN ('telefono', 'estado') GROUP BY TABLE_NAME HAVING COUNT(*)=2"
    )
    disponibles = {fila["tabla"] for fila in cur.fetchall()}
    cur.execute("SELECT id, nombre_visible, nombre_tabla_base FROM areas ORDER BY id")
    areas = cur.fetchall()
    cur.execute(
        "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE()"
        " AND TABLE_NAME='reservo_bases_contacto' AND COLUMN_NAME='area_id'"
    )
    listas = ()
    if cur.fetchone():
        cur.execute("SELECT id, area_id, nombre, clinica_codigo FROM reservo_bases_contacto ORDER BY id")
        listas = cur.fetchall()
    por_area = {fila["area_id"]: fila["clinica_codigo"] for fila in listas if fila["area_id"] is not None}
    asignadas = {}
    if manual:
        cur.execute("SELECT base_id,tabla,clinica_codigo FROM recuperacion_clinicas_bases")
        asignadas = {(fila["base_id"], fila["tabla"]): fila["clinica_codigo"] for fila in cur.fetchall()}
        if "pacientes_prod" in disponibles:
            areas = [*areas, {"id": -1, "nombre_visible": "Producción", "nombre_tabla_base": "pacientes_prod"}]

    def resolver(codigo, nombre, tabla):
        if manual and codigo and codigo.strip():
            # Las clínicas nuevas también se pueden identificar por código explícito.
            codigo = codigo.strip().upper()
            return _CLINICAS.get(codigo, codigo)
        return _clinica_base(codigo, nombre, tabla)

    grupos = {}
    for area in areas:
        tabla = area["nombre_tabla_base"]
        if tabla not in disponibles or not tabla_valida(tabla) or tabla == "pacientes_dev":
            continue
        nombre = area["nombre_visible"] or tabla
        codigo = por_area.get(area["id"]) or asignadas.get((area["id"], tabla))
        clinica = resolver(codigo, nombre, tabla)
        if clinica:
            grupos.setdefault(clinica, {})[(tabla, None)] = nombre
    if "reservo_lista_pacientes" in disponibles:
        for lista in listas:
            clinica = resolver(lista["clinica_codigo"], lista["nombre"], "")
            if lista["area_id"] is None and clinica:
                grupos.setdefault(clinica, {})[("reservo_lista_pacientes", lista["id"])] = lista["nombre"]
    return grupos


def grupo_de_base(cur, origen):
    """Resuelve las bases en el servidor sin aceptar destinos del navegador."""
    for clinica, bases in _bases_por_clinica(cur, manual=True).items():
        if origen in bases:
            return clinica, bases
    return None, {}


def _hubo_envios_de_campana(cur, fecha: dt.date) -> bool:
    dia_siguiente = fecha + dt.timedelta(days=1)
    # El historial manual usa la hora local del servidor, mientras que
    # programado_para guarda la hora chilena elegida en el formulario.
    limites_locales = tuple(dt.datetime.combine(dia, dt.time.min, _CHILE).astimezone().replace(tzinfo=None)
                            for dia in (fecha, dia_siguiente))
    cur.execute(
        "SELECT 1 FROM log_envios l JOIN envios e ON e.id=l.envio_id"
        " WHERE e.programado_id IS NULL AND l.fecha_hora >= %s AND l.fecha_hora < %s"
        " AND e.base_datos NOT IN ('paciente_reagendar','pacientes_dev','simulacion')"
        " AND l.whatsapp_message_id IS NOT NULL AND l.whatsapp_message_id<>'' LIMIT 1",
        limites_locales,
    )
    if cur.fetchone():
        return True
    cur.execute(
        "SELECT 1 FROM envios_programados p JOIN envios e ON e.programado_id=p.id"
        " JOIN log_envios l ON l.envio_id=e.id"
        " WHERE p.ambiente='produccion' AND p.programado_para >= %s AND p.programado_para < %s"
        " AND e.base_datos NOT IN ('paciente_reagendar','pacientes_dev','simulacion')"
        " AND l.whatsapp_message_id IS NOT NULL AND l.whatsapp_message_id<>'' LIMIT 1",
        (fecha, dia_siguiente),
    )
    return cur.fetchone() is not None


def _queda_programado_del_dia(cur, fecha: dt.date) -> bool:
    cur.execute(
        "SELECT 1 FROM envios_programados WHERE ambiente='produccion'"
        " AND estado IN ('aprobado','enviando')"
        " AND programado_para >= %s AND programado_para < %s LIMIT 1",
        (fecha, fecha + dt.timedelta(days=1)),
    )
    return cur.fetchone() is not None


def _ejecutar_diaria(fecha: dt.date, permitir_primera: bool, *, dia_abierto: bool = False) -> bool:
    """Procesa como máximo una clínica por turno y conserva el avance diario."""
    with conectar() as conn, conn.cursor() as cur, bloquear(cur) as tomado:
        if not tomado:
            return False
        cur.execute(
            "SELECT d.fecha, d.finalizada, d.sincronizacion_id, h.bases"
            " FROM pacientes_sincronizaciones_diarias d"
            " JOIN pacientes_sincronizaciones h ON h.id=d.sincronizacion_id"
            " ORDER BY d.fecha DESC LIMIT 1"
        )
        ultima = cur.fetchone()
        if (not ultima and not permitir_primera) or (ultima and ultima["finalizada"] and ultima["fecha"] >= fecha):
            return True
        activa = ultima if ultima and not ultima["finalizada"] else None
        if activa is None and not _hubo_envios_de_campana(cur, fecha):
            # La primera consulta puede llegar antes que el último envío.
            # Un programado atrasado sigue atribuido a su fecha prevista.
            return not dia_abierto and not _queda_programado_del_dia(cur, fecha)
        if segundos_de_espera(cur):
            return False
        fecha_activa = activa["fecha"] if activa else fecha
        detalle = json.loads(activa["bases"]) if activa else []
        completadas = {base["clinica"] for base in detalle}
        pendientes = [(clinica, bases) for clinica, bases in sorted(_bases_por_clinica(cur).items())
                      if len(bases) >= 2 and clinica not in completadas]
        if pendientes:
            clinica, bases = pendientes[0]
            cambios = propagar_enviados(cur, sorted(bases))
            detalle.extend({"nombre": bases[base], "clinica": clinica, **resultado}
                           for base, resultado in cambios.items())
        finalizada = len(pendientes) <= 1
        if activa:
            cur.execute(
                "UPDATE pacientes_sincronizaciones SET bases=%s, creado=UTC_TIMESTAMP() WHERE id=%s",
                (json.dumps(detalle, ensure_ascii=False), activa["sincronizacion_id"]),
            )
            cur.execute(
                "UPDATE pacientes_sincronizaciones_diarias SET finalizada=%s WHERE fecha=%s",
                (finalizada, fecha_activa),
            )
        else:
            registrar_historial(cur, detalle, fecha_activa, finalizada=finalizada)
        conn.commit()
    return finalizada and fecha_activa == fecha


def _fecha_diaria_vencida(ahora: dt.datetime) -> dt.date:
    local = ahora.astimezone(_CHILE)
    return local.date() if local.time() >= _HORA_DIARIA else local.date() - dt.timedelta(days=1)


async def loop_diario() -> None:
    revisada = None
    permitir_primera = False
    while True:
        ahora = dt.datetime.now(_CHILE)
        fecha = _fecha_diaria_vencida(ahora)
        permitir_primera = permitir_primera or fecha == ahora.date()
        if fecha != revisada:
            try:
                with accion_de_error("sincronización diaria de pacientes"):
                    if await asyncio.to_thread(_ejecutar_diaria, fecha, permitir_primera,
                                               dia_abierto=fecha == ahora.date()):
                        revisada = fecha
            except Exception as exc:
                log_error("sincronización diaria de pacientes", exc, solo_tipo=True)
                await asyncio.sleep(60)
                continue
        await asyncio.sleep(15)
