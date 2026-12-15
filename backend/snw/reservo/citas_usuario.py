"""Exporta contactos de citas creadas por un usuario, sin enviar mensajes."""
import asyncio
from datetime import date, timedelta
from hashlib import sha256
import json
import math
import re
import time
import unicodedata
from urllib.parse import urlparse, parse_qs

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from pymysql.err import IntegrityError, OperationalError

from db import auditoria_registrar, conectar, config_all, log_error
from snw.reservo import historiales, reservo_bases, reservo_pacientes as rp
from snw.reservo.reservo_catalogo import RESERVO_CLINICAS, clave_token
from snw.seguridad.supresion import (bloquear_huella_baja, limpiar_cerrojos_baja_inactivos,
                                    telefonos_bloqueados_para_envio)


ESPERAS_REINTENTO = (30, 120, 300)


class Periodo(BaseModel):
    clinica: str
    desde: date
    hasta: date
    actualizar_cache: bool = False


class Solicitud(Periodo):
    autor: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    nombre: str = Field(min_length=1, max_length=100)


def configurar_tablas(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservo_usuarios (
          clinica VARCHAR(8) NOT NULL,
          usuario_uuid VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
          username VARCHAR(255) NULL,
          primera_deteccion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          ultima_deteccion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
          PRIMARY KEY (clinica, usuario_uuid)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservo_exportaciones_usuario (
          id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
          operador VARCHAR(150) NOT NULL, activa TINYINT NULL DEFAULT 1,
          clinica VARCHAR(8) NOT NULL, autor VARCHAR(128) NOT NULL,
          desde DATE NOT NULL, hasta DATE NOT NULL, nombre VARCHAR(100) NOT NULL,
          estado VARCHAR(20) NOT NULL DEFAULT 'PENDIENTE',
          revisadas INT DEFAULT 0, coincidencias INT DEFAULT 0, sin_autor INT DEFAULT 0,
          contactos INT DEFAULT 0, base_id INT NULL, error VARCHAR(255),
          UNIQUE KEY uq_exportacion_activa (operador,activa),
          KEY idx_exportaciones_pendientes (activa,id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservo_citas_avance (
          job_id BIGINT UNSIGNED PRIMARY KEY, fecha DATE NOT NULL,
          revisadas_dia LONGTEXT NOT NULL, usuarios LONGTEXT NOT NULL,
          intentos INT NOT NULL DEFAULT 0, reintentar_en DATETIME NULL,
          FOREIGN KEY (job_id) REFERENCES reservo_exportaciones_usuario(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS reservo_citas_borrador (
          job_id BIGINT UNSIGNED NOT NULL,
          telefono_1 VARCHAR(40) NOT NULL, uuid VARCHAR(80) NOT NULL,
          nombre VARCHAR(200), apellido_paterno VARCHAR(200), apellido_materno VARCHAR(200),
          PRIMARY KEY (job_id,telefono_1), KEY idx_borrador_tel (telefono_1),
          KEY idx_borrador_cliente (job_id,uuid),
          FOREIGN KEY (job_id) REFERENCES reservo_exportaciones_usuario(id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    historiales.configurar(cur)
    cur.execute("SHOW INDEX FROM reservo_citas_borrador WHERE Key_name='idx_borrador_cliente'")
    if not cur.fetchone():
        cur.execute("ALTER TABLE reservo_citas_borrador ADD INDEX idx_borrador_cliente (job_id,uuid)")


def listar_usuarios(clinica):
    if clinica not in RESERVO_CLINICAS:
        raise HTTPException(422, detail="Clínica no válida.")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT usuario_uuid,username FROM reservo_usuarios WHERE clinica=%s"
                    " ORDER BY username IS NULL,username,usuario_uuid", (clinica,))
        return {"items": cur.fetchall()}


def crear(body, operador):
    if body.clinica not in RESERVO_CLINICAS or body.hasta < body.desde:
        raise HTTPException(422, detail="Revisa la clínica y las fechas.")
    # Solo la ruta de exportación recibe autor. Sin autor se actualiza el directorio.
    autor, nombre = "", "Directorio de usuarios"
    if isinstance(body, Solicitud):
        autor, nombre = body.autor, body.nombre
        try:
            rp.generar_nombre_base(body.clinica, nombre, fecha_periodo=body.desde)
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
    if not (config_all(refresh=True).get(clave_token(body.clinica)) or "").strip():
        raise HTTPException(409, detail="Configura el token de Reservo de esta clínica.")
    with conectar() as conn, conn.cursor() as cur:
        try:
            cur.execute("INSERT INTO reservo_exportaciones_usuario (operador,clinica,autor,desde,hasta,nombre,actualizar_cache)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (operador, body.clinica, autor, body.desde, body.hasta, nombre, body.actualizar_cache))
        except IntegrityError as exc:
            if exc.args[0] == 1062:
                raise HTTPException(409, detail="Ya tienes una exportación en curso.") from exc
            raise
        job_id = cur.lastrowid
        # Conservar solo los borradores visibles en las diez búsquedas del operador.
        cur.execute("SELECT id FROM reservo_exportaciones_usuario WHERE operador=%s ORDER BY id DESC LIMIT 10",
                    (operador,))
        minimo = min(r["id"] for r in cur.fetchall())
        cur.execute("DELETE d FROM reservo_citas_borrador d JOIN reservo_exportaciones_usuario j"
                    " ON j.id=d.job_id WHERE j.operador=%s AND j.id<%s", (operador, minimo))
        cur.execute("DELETE d FROM reservo_citas_avance d JOIN reservo_exportaciones_usuario j"
                    " ON j.id=d.job_id WHERE j.operador=%s AND j.id<%s", (operador, minimo))
        conn.commit()
    auditoria_registrar(operador, "reservo_citas_usuario" if autor else "reservo_usuarios", str(job_id), body.clinica)
    return {"id": job_id}


def estado(operador):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT j.*, b.nombre AS base_nombre, a.id AS area_id, av.fecha AS fecha_pendiente,"
                    " (SELECT COUNT(*) FROM reservo_citas_borrador d WHERE d.job_id=j.id) AS disponibles"
                    " FROM reservo_exportaciones_usuario j LEFT JOIN reservo_bases_contacto b ON b.id=j.base_id"
                    " LEFT JOIN reservo_citas_avance av ON av.job_id=j.id"
                    " LEFT JOIN areas a ON a.id=b.area_id WHERE j.operador=%s ORDER BY j.id DESC LIMIT 10",
                    (operador,))
        return {"items": cur.fetchall()}


def reanudar(job_id, operador):
    with conectar() as conn, conn.cursor() as cur:
        try:
            cur.execute("UPDATE reservo_exportaciones_usuario j JOIN reservo_citas_avance av ON av.job_id=j.id"
                        " SET j.activa=1,j.estado='BUSCANDO',j.error=NULL,av.intentos=0,av.reintentar_en=NULL"
                        " WHERE j.id=%s AND j.operador=%s AND j.estado='INTERRUMPIDA' AND j.activa IS NULL"
                        " AND j.base_id IS NULL", (job_id, operador))
        except IntegrityError as exc:
            if exc.args[0] == 1062:
                raise HTTPException(409, detail="Espera a que termine la otra búsqueda.") from exc
            raise
        if not cur.rowcount:
            raise HTTPException(409, detail="Esta búsqueda no se puede reanudar.")
        conn.commit()
    auditoria_registrar(operador, "reservo_reanudar", str(job_id))
    return {"id": job_id}


def transformar(job_id, operador):
    with conectar() as conn, conn.cursor() as cur:
        try:
            cur.execute("UPDATE reservo_exportaciones_usuario SET activa=1,estado='PUBLICANDO',error=NULL"
                        " WHERE id=%s AND operador=%s AND activa IS NULL AND autor<>''"
                        " AND ((estado IN ('LISTA','ERROR') AND EXISTS"
                        " (SELECT 1 FROM reservo_citas_borrador WHERE job_id=%s))"
                        " OR (estado='ERROR' AND base_id IS NOT NULL))", (job_id, operador, job_id))
        except IntegrityError as exc:
            if exc.args[0] == 1062:
                raise HTTPException(409, detail="Espera a que termine la otra búsqueda.") from exc
            raise
        if not cur.rowcount:
            raise HTTPException(409, detail="Esta búsqueda ya se procesó o no tiene contactos disponibles.")
        conn.commit()
    auditoria_registrar(operador, "reservo_transformar", str(job_id))
    return {"id": job_id}


def cancelar(job_id, operador):
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("UPDATE reservo_exportaciones_usuario SET activa=NULL,estado='CANCELADA'"
                    " WHERE id=%s AND operador=%s AND activa=1 AND base_id IS NULL"
                    " AND estado<>'PUBLICANDO'", (job_id, operador))
        if not cur.rowcount:
            raise HTTPException(409, detail="La exportación ya terminó o está publicando la base.")
        cur.execute("DELETE FROM reservo_citas_borrador WHERE job_id=%s", (job_id,))
        cur.execute("DELETE FROM reservo_citas_avance WHERE job_id=%s", (job_id,))
        conn.commit()
    return {"ok": True}


async def _paginas(cliente, ruta, parametros):
    # Solo extraer el cursor. Nunca enviar el token a una URL devuelta por la API.
    vistos = set()
    for _ in range(rp.MAX_PAGINAS):
        pagina = await cliente.consultar_pagina(ruta, parametros)
        if "pagina_siguiente" not in pagina:
            raise rp.ReservoError("Reservo no confirmó la paginación de las citas.")
        yield pagina["resultados"]
        enlace = pagina["pagina_siguiente"]
        if not enlace:
            return
        url = urlparse(str(enlace))
        cursor = (parse_qs(url.query).get("pagina") or [""])[0]
        if (url.hostname not in (None, "reservo.cl") or
                (url.path and url.path != "/APIpublica/v2/" + ruta) or not cursor or cursor in vistos):
            raise rp.ReservoError("Reservo devolvió una página no válida o repetida.")
        vistos.add(cursor)
        parametros = {**parametros, "pagina": cursor}
    raise rp.ReservoError("Se alcanzó el límite de páginas de Reservo.")


async def _autor(cliente, cita_id, *, directorio):
    usuarios = {}
    autor = ""
    async for eventos in _paginas(cliente, f"citas/{cita_id}/historial/", {}):
        for evento in eventos:
            usuario = evento.get("usuario")
            if not isinstance(usuario, dict):
                continue
            uid = str(usuario.get("uuid") or "").strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", uid):
                continue
            nombre = rp.texto_cliente(usuario, "username", 255)
            if uid not in usuarios or (nombre and not usuarios[uid]):
                usuarios[uid] = nombre
            motivo = unicodedata.normalize("NFD", str(evento.get("motivo") or "").casefold())
            motivo = "".join(c for c in motivo if not unicodedata.combining(c))
            if not autor and re.fullmatch(r"creacion\s+de\s+(la\s+)?cita\.?", motivo.strip()):
                autor = uid
                if not directorio:
                    return autor, usuarios
    return autor, usuarios


class Cancelada(Exception):
    pass


def _guardar_contactos(cur, job, pacientes, permitidos):
    filas, cerrojos = [], []
    for tel in sorted(permitidos):
        huella, baja = bloquear_huella_baja(cur, tel)
        if baja:
            continue
        cerrojos.append(huella)
        cur.execute("SELECT estado FROM supresion_telefonos WHERE huella=%s FOR UPDATE", (huella,))
        supresion = cur.fetchone()
        if supresion and supresion["estado"] != "exento":
            continue
        p = pacientes[tel]
        filas.append((job["id"], tel, p["uuid"], *(rp.texto_cliente(p, k, 200)
                      for k in ("nombre", "apellido_paterno", "apellido_materno"))))
    if filas:
        cur.executemany("DELETE FROM reservo_citas_borrador WHERE job_id=%s AND uuid=BINARY %s",
                        [(fila[0], fila[2]) for fila in filas])
        cur.executemany("INSERT INTO reservo_citas_borrador"
                        " (job_id,telefono_1,uuid,nombre,apellido_paterno,apellido_materno)"
                        " VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE uuid=VALUES(uuid),"
                        " nombre=VALUES(nombre),apellido_paterno=VALUES(apellido_paterno),"
                        " apellido_materno=VALUES(apellido_materno)", filas)
    limpiar_cerrojos_baja_inactivos(cur, cerrojos)


def _progreso(job, fase, pendientes, *, fecha, vistos, usuarios, contactos, cliente, nuevos):
    permitidos = set(contactos) - telefonos_bloqueados_para_envio(set(contactos)) if contactos else set()
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT estado FROM reservo_exportaciones_usuario WHERE id=%s AND activa=1 FOR UPDATE",
                    (job["id"],))
        if not cur.fetchone():
            raise Cancelada()
        if pendientes:
            cur.executemany(
                "INSERT INTO reservo_usuarios (clinica,usuario_uuid,username) VALUES (%s,%s,%s)"
                " ON DUPLICATE KEY UPDATE username=COALESCE(VALUES(username),username),"
                " ultima_deteccion=CURRENT_TIMESTAMP",
                [(job["clinica"], uid, nombre) for uid, nombre in pendientes.items()])
        historiales.guardar(cur, cliente, job, nuevos)
        if permitidos:
            _guardar_contactos(cur, job, contactos, permitidos)
        # El cursor y los resultados quedan confirmados en la misma transacción.
        if fase == "BUSCANDO":
            cur.execute("UPDATE reservo_citas_avance SET intentos=IF(fecha<>%s,0,intentos),fecha=%s,"
                        " revisadas_dia=%s,usuarios=%s WHERE job_id=%s",
                        (fecha, fecha, json.dumps(sorted(vistos)),
                         json.dumps(sorted(usuarios) if not job["autor"] else []), job["id"]))
        else:
            cur.execute("DELETE FROM reservo_citas_avance WHERE job_id=%s", (job["id"],))
            cur.execute("SELECT COUNT(*) AS n FROM reservo_citas_borrador WHERE job_id=%s", (job["id"],))
            n = cur.fetchone()["n"]
            fase = "LISTA" if n else "COMPLETADA"
            cur.execute("UPDATE reservo_exportaciones_usuario SET activa=NULL,contactos=%s WHERE id=%s",
                        (n, job["id"]))
        cur.execute("UPDATE reservo_exportaciones_usuario SET estado=%s,revisadas=%s,coincidencias=%s,"
                    "sin_autor=%s WHERE id=%s", (fase, job["revisadas"], job["coincidencias"],
                                                job["sin_autor"], job["id"]))
        conn.commit()
    pendientes.clear()
    contactos.clear()


async def _resolver_pagina(cliente, job, pagina, vistos, cur, guardar):
    citas = {}
    for cita in pagina:
        if not isinstance(cita, dict) or not cita.get("uuid"):
            raise rp.ReservoError("Reservo devolvió una cita sin identificador.")
        marca = sha256(str(cita["uuid"]).encode()).hexdigest()
        if marca not in vistos:
            citas.setdefault(marca, cita)
    marcas = list(citas)
    for i in range(0, len(marcas), 250):
        tramo = marcas[i:i+250]
        cache = historiales.leer(cur, cliente, job, tramo)
        for inicio in range(0, len(tramo), cliente.concurrencia):
            lote = tramo[inicio:inicio+cliente.concurrencia]
            tareas = {m: asyncio.create_task(_autor(cliente, citas[m]["uuid"], directorio=not job["autor"]))
                      for m in lote if m not in cache}
            # Mantener el orden de Reservo aunque las respuestas lleguen desordenadas.
            try:
                if tareas:
                    pendientes = set(tareas.values())
                    while pendientes:
                        _, pendientes = await asyncio.wait(pendientes, timeout=cliente.guardado)
                        if pendientes:
                            guardar()
                fallo = None
                for marca in lote:
                    if marca in cache:
                        cliente.aciertos += 1
                        yield marca, citas[marca], cache[marca], {}, True
                    elif tareas[marca].exception():
                        fallo = fallo or tareas[marca].exception()
                    else:
                        autor, usuarios = tareas[marca].result()
                        yield marca, citas[marca], autor, usuarios, False
                if fallo:
                    raise fallo
            finally:
                for tarea in tareas.values():
                    if not tarea.done():
                        tarea.cancel()
                if tareas:
                    await asyncio.gather(*tareas.values(), return_exceptions=True)


async def _buscar(job, cliente, cur):
    nuevos = {}
    directorio = not job["autor"]
    usuarios = dict.fromkeys(json.loads(job.get("usuarios") or "[]"))
    vistos = set(json.loads(job.get("revisadas_dia") or "[]"))
    pendientes, pacientes = {}, {}
    avance = time.monotonic()
    fecha = job.get("fecha") or job["desde"]

    def guardar(fase="BUSCANDO"):
        _progreso(job, fase, pendientes, fecha=fecha, vistos=vistos, usuarios=usuarios,
                  cliente=cliente, nuevos=nuevos, contactos={p["telefono_1"]: p for p in pacientes.values()})
        pacientes.clear()
        nuevos.clear()

    while True:
        params = {"fecha_inicial": fecha.isoformat(), "fecha_final": fecha.isoformat()}
        try:
            async for pagina in _paginas(cliente, "citas/", params):
                async for marca, cita, autor, detectados, reutilizado in _resolver_pagina(
                        cliente, job, pagina, vistos, cur, guardar):
                    if not reutilizado:
                        nuevos[marca] = autor
                    persona = rp.cliente_valido(cita) if not directorio and autor == job["autor"] else None
                    if persona:
                        uid = rp.normalizar_cliente_uuid(persona["uuid"])
                        pacientes[uid] = {"uuid": uid, **{k: persona.get(k) for k in (
                            "nombre", "apellido_paterno", "apellido_materno", "telefono_1")}}
                    for uid, nombre in detectados.items():
                        if uid not in usuarios or (nombre and not usuarios[uid]):
                            usuarios[uid] = pendientes[uid] = nombre
                    vistos.add(marca)
                    job["revisadas"] += 1
                    if not autor:
                        job["sin_autor"] += 1
                    if directorio:
                        job["coincidencias"] = len(usuarios)
                    elif autor == job["autor"]:
                        job["coincidencias"] += 1
                    if len(pacientes) >= cliente.lote or time.monotonic() - avance >= cliente.guardado:
                        guardar()
                        avance = time.monotonic()
        except rp.ReservoError:
            # Solo se confirman historiales completos. Si falla MySQL se
            # conserva el punto anterior sin repetir una escritura incierta.
            guardar()
            raise
        if fecha == job["hasta"]:
            break
        fecha += timedelta(days=1)
        vistos.clear()
        guardar()
        avance = time.monotonic()
    if directorio and job["revisadas"] and not usuarios:
        raise rp.ReservoError("Los historiales consultados no contienen UUID de usuario verificables.")
    if not directorio and job["revisadas"] and job["sin_autor"] == job["revisadas"]:
        raise rp.ReservoError("Reservo no informó el UUID de creación en ninguna cita. Revisa el historial y los permisos.")
    guardar("FINALIZAR")


def _publicar(job, pacientes):
    if not pacientes:
        return
    permitidos = set(pacientes) - telefonos_bloqueados_para_envio(set(pacientes))
    if not permitidos:
        return
    codigo = job["clinica"]
    datos = rp.generar_nombre_base(codigo, job["nombre"], fecha_periodo=job["desde"])
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK('snw-reservo-listas',30) AS ok")
        if not cur.fetchone()["ok"]:
            raise rp.ReservoError("Hay otra publicación en curso. Intenta de nuevo.")
        try:
            cur.execute("SELECT id FROM reservo_exportaciones_usuario"
                        " WHERE id=%s AND activa=1 AND base_id IS NULL FOR UPDATE",
                        (job["id"],))
            if not cur.fetchone():
                raise Cancelada()
            filas, cerrojos = [], []
            for tel in sorted(permitidos):
                p = pacientes[tel]
                _, paciente_id = rp._guardar_paciente_cursor(cur, codigo, p, [], huellas_baja_inactivas=cerrojos)
                if paciente_id:
                    apellido = " ".join(str(p.get(k) or "").strip() for k in ("apellido_paterno", "apellido_materno"))
                    filas.append((paciente_id, rp.normalizar_cliente_uuid(p["uuid"]),
                                  rp.texto_cliente(p, "nombre", 200), apellido.strip()[:200], tel))
            if not filas:
                conn.rollback()
                return
            nombre = datos["nombre"]
            cur.execute("SELECT id FROM reservo_bases_contacto WHERE nombre=%s", (nombre,))
            if cur.fetchone():
                nombre = f"{nombre[:125]}_{job['id']}"
            cur.execute("INSERT INTO reservo_bases_contacto (nombre_personalizado,nombre,clinica_codigo,"
                        "origen,sync_job_id,tratamientos_json,fecha_desde,fecha_hasta,mes,anio,creado_por)"
                        " VALUES (%s,%s,%s,'CITAS_USUARIO',NULL,'[]',%s,%s,%s,%s,%s)",
                        (datos["nombre_personalizado"], nombre, codigo, job["desde"], job["hasta"],
                         datos["mes"], job["desde"].year, job["operador"]))
            lista = cur.lastrowid
            cur.executemany("INSERT INTO reservo_lista_pacientes (lista_id,paciente_id,cliente_uuid,nombre,"
                            "apellido,telefono,telefono_valido) VALUES (%s,%s,%s,%s,%s,%s,1)",
                            [(lista, *fila) for fila in filas])
            limpiar_cerrojos_baja_inactivos(cur, cerrojos)
            cur.execute("DELETE FROM reservo_citas_borrador WHERE job_id=%s", (job["id"],))
            cur.execute("UPDATE reservo_exportaciones_usuario SET base_id=%s,contactos=%s,estado='PUBLICANDO'"
                        " WHERE id=%s", (lista, len(filas), job["id"]))
            conn.commit()
            job["base_id"] = lista
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.execute("SELECT RELEASE_LOCK('snw-reservo-listas')")


async def _ejecutar_busqueda(job, cliente, cur):
    inicio = time.monotonic()
    inicial = job["revisadas"]
    try:
        async with cliente.http:
            await _buscar(job, cliente, cur)
    finally:
        duracion = max(time.monotonic() - inicio, 0.001)
        print(f"[RESERVO] búsqueda={job['id']} duración_s={duracion:.2f} "
              f"revisadas={job['revisadas'] - inicial} cache={cliente.aciertos} "
              f"solicitudes={cliente.solicitudes} solicitudes_s={cliente.solicitudes / max(1, duracion):.2f} "
              f"reintentos={cliente.reintentos}", flush=True)


def procesar():
    disponibles = (" FROM reservo_exportaciones_usuario j LEFT JOIN reservo_citas_avance a ON a.job_id=j.id"
                   " WHERE j.activa=1 AND (a.reintentar_en IS NULL OR a.reintentar_en<=UTC_TIMESTAMP())"
                   " ORDER BY j.id LIMIT 1")
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("SELECT j.id" + disponibles)
        if not cur.fetchone():
            return False
        cur.execute("SELECT GET_LOCK('snw-citas-usuario',0) AS ok")
        if not cur.fetchone()["ok"]:
            return False
        # El cierre de la conexión libera el candado. Sin transacción durante las llamadas HTTP.
        conn.autocommit(True)
        cur.execute("SELECT j.*,a.fecha,a.revisadas_dia,a.usuarios,a.intentos" + disponibles)
        job = cur.fetchone()
        if not job:
            return False
        error = None
        buscando = not job["base_id"] and job["estado"] != "PUBLICANDO"
        temporal = False
        cliente = None
        try:
            if job["estado"] == "PUBLICANDO" and not job["base_id"]:
                cur.execute("SELECT * FROM reservo_citas_borrador WHERE job_id=%s", (job["id"],))
                _publicar(job, {p["telefono_1"]: p for p in cur.fetchall()})
                if not job["base_id"]:
                    cur.execute("DELETE FROM reservo_citas_borrador WHERE job_id=%s", (job["id"],))
                    cur.execute("UPDATE reservo_exportaciones_usuario SET contactos=0 WHERE id=%s", (job["id"],))
            elif not job["base_id"]:
                if not job["fecha"]:
                    job.update(revisadas=0, coincidencias=0, sin_autor=0)
                    cur.execute("UPDATE reservo_exportaciones_usuario SET revisadas=0,coincidencias=0,sin_autor=0"
                                " WHERE id=%s AND activa=1", (job["id"],))
                    cur.execute("INSERT INTO reservo_citas_avance (job_id,fecha,revisadas_dia,usuarios)"
                                " SELECT id,desde,'[]','[]' FROM reservo_exportaciones_usuario"
                                " WHERE id=%s AND activa=1", (job["id"],))
                cur.execute("UPDATE reservo_exportaciones_usuario SET estado='BUSCANDO',error=NULL"
                            " WHERE id=%s AND activa=1", (job["id"],))
                cfg = config_all(refresh=True)
                token = (cfg.get(clave_token(job["clinica"])) or "").strip()
                cliente = historiales.ClienteHistoriales(token, cfg)
                asyncio.run(_ejecutar_busqueda(job, cliente, cur))
                auditoria_registrar(job["operador"], "reservo_citas_resultado", str(job["id"]),
                                    f"Coincidencias: {job['coincidencias']}")
                return True
            if job["base_id"]:
                reservo_bases.integrar_bases(job["base_id"])
        except Cancelada:
            return True
        except rp.ReservoError as exc:
            error = exc.categoria
            temporal = (exc.status_code == 429 or (exc.status_code or 0) >= 500
                        or isinstance(exc.__cause__, (TimeoutError, OSError, httpx.TransportError)))
        except Exception as exc:
            temporal = isinstance(exc, OperationalError)
            log_error(f"exportar citas Reservo #{job['id']}", exc, solo_tipo=True)
            error = "No se pudo completar la exportación. Revisa los logs de SNW."
        if buscando and error:
            cur.execute("SELECT intentos FROM reservo_citas_avance WHERE job_id=%s", (job["id"],))
            avance = cur.fetchone()
            if not avance:
                cur.execute("SELECT id FROM reservo_exportaciones_usuario WHERE id=%s AND activa=1", (job["id"],))
                if cur.fetchone():
                    raise RuntimeError("No se pudo guardar el avance de la búsqueda.")
                return True
            intento = avance["intentos"]
            espera = ESPERAS_REINTENTO[intento] if temporal and intento < len(ESPERAS_REINTENTO) else None
            if espera and cliente:
                espera = max(espera, math.ceil(cliente.pausa - time.monotonic()))
            cur.execute("UPDATE reservo_exportaciones_usuario j JOIN reservo_citas_avance a ON a.job_id=j.id"
                        " SET j.activa=%s,j.estado=%s,j.error=%s,a.intentos=a.intentos+1,"
                        " a.reintentar_en=TIMESTAMPADD(SECOND,%s,UTC_TIMESTAMP()) WHERE j.id=%s AND j.activa=1",
                        (1 if espera else None, "REINTENTO" if espera else "INTERRUMPIDA",
                         error, espera, job["id"]))
            if cur.rowcount:
                auditoria_registrar(job["operador"], "reservo_citas_resultado", str(job["id"]), error)
            return True
        cur.execute("UPDATE reservo_exportaciones_usuario SET activa=NULL,estado=%s,error=%s"
                    " WHERE id=%s AND activa=1", ("ERROR" if error else "COMPLETADA", error, job["id"]))
        if cur.rowcount:
            auditoria_registrar(job["operador"], "reservo_citas_resultado", str(job["id"]),
                                error or (f"Base {job['base_id'] or 'sin contactos'}" if job["autor"]
                                          else f"Usuarios detectados: {job['coincidencias']}"))
        return True


def _limpiar_cache():
    with conectar() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM reservo_autores_cache WHERE vence<=UTC_TIMESTAMP() ORDER BY vence LIMIT 1000")
        conn.commit()
        return cur.rowcount


async def loop_trabajos():
    limpieza = 0
    while True:
        try:
            if time.monotonic() >= limpieza:
                limpieza = time.monotonic() + 600
                if await asyncio.to_thread(_limpiar_cache) == 1000:
                    limpieza = time.monotonic() + 10
            if await asyncio.to_thread(procesar):
                continue
        except Exception as exc:
            log_error("exportaciones por usuario Reservo", exc, solo_tipo=True)
        await asyncio.sleep(5)
