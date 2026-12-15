"""Cola durable. Solo se persisten referencias a fichas y huellas, nunca el texto personalizado."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading
import time

import pymysql
from fastapi import HTTPException

import db
from snw.infraestructura.rendimiento import valor
from snw.pacientes.servicio_areas import tabla_valida
from snw.pacientes.telefono import normalizar_telefono
from snw.seguridad.supresion import huella_telefono

habilitada = False
deteniendo = threading.Event()


def preparar():
    with db.conectar() as conn, conn.cursor() as cur:
        instalar(cur)
        conn.commit()


def instalar(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS snw_despachos (
        id CHAR(8) PRIMARY KEY, envio_id BIGINT NOT NULL UNIQUE,
        base_activa VARCHAR(160) UNIQUE, estado VARCHAR(20) NOT NULL,
        control VARCHAR(12) NOT NULL DEFAULT 'activo', datos TEXT NOT NULL,
        enviados INT NOT NULL DEFAULT 0, fallidos INT NOT NULL DEFAULT 0,
        ritmo FLOAT NOT NULL DEFAULT 0, segundo INT NOT NULL DEFAULT 0,
        actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, INDEX idx_despachos (estado,creado)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
    cur.execute("""CREATE TABLE IF NOT EXISTS snw_despacho_turnos (
        job_id CHAR(8) NOT NULL, paciente_id BIGINT UNSIGNED NOT NULL,
        huella CHAR(64) CHARACTER SET ascii NOT NULL, estado VARCHAR(12) NOT NULL DEFAULT 'pendiente',
        PRIMARY KEY(job_id,paciente_id), INDEX idx_pendientes(job_id,estado,paciente_id),
        FOREIGN KEY(job_id) REFERENCES snw_despachos(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")


def firma(plantilla):
    campos = ("id", "clave", "texto", "centro_codigo", "whatsapp_template_id", "botones",
              "encabezado", "pie", "media", "whatsapp_template", "whatsapp_template_lang", "area_id", "encabezado_texto", "encabezado_media")
    return hashlib.sha256(json.dumps([plantilla.get(c) for c in campos], sort_keys=True,
                                     default=str).encode()).hexdigest()


def encolar(jid, job):
    if not job.get("envio_id"):
        raise HTTPException(503, detail="No se pudo crear el registro de envío.")
    datos = {k: job.get(k) for k in ("base", "ambiente", "area_id", "tabla_area", "usuario", "total",
                                      "programado_id", "nombre_enviador", "envio_id", "invalidos", "clave_unica")}
    datos["emisor"] = {k: job["emisor"].get(k) for k in ("codigo", "nombre", "phoneNumberId", "phoneNumber")}
    datos["plantilla"] = {k: job["plantilla"].get(k) for k in ("id", "nombre", "whatsapp_template_id")}
    datos["firma"] = firma(job["plantilla"])
    filas = [(jid, d["id"], huella_telefono(d["telefono"])) for d in job["destinatarios"]]
    with db.conectar() as conn, conn.cursor() as cur:
        try:
            cur.execute("INSERT INTO snw_despachos(id,envio_id,base_activa,estado,datos)"
                        " VALUES (%s,%s,%s,'en_proceso',%s)",
                        (jid, job["envio_id"], job["base"], json.dumps(datos)))
            cur.executemany("INSERT INTO snw_despacho_turnos(job_id,paciente_id,huella) VALUES (%s,%s,%s)", filas)
            if job.get("programado_id"):
                cur.execute("UPDATE envios_programados SET job_id=%s WHERE id=%s AND estado='enviando'",
                            (jid, job["programado_id"]))
                if not cur.rowcount:
                    raise HTTPException(409, detail="El programado cambió de estado.")
            conn.commit()
        except pymysql.err.IntegrityError as exc:
            raise HTTPException(409, detail="La base ya está en uso o contiene destinatarios repetidos.") from exc


def _leer(f):
    j = json.loads(f["datos"])
    j.pop("firma", None)
    j.setdefault("detalle", "")
    pausa = f["control"] == "pausa" and f["base_activa"] is not None
    return dict(j, estado="pausado" if pausa else f["estado"], pausado=pausa,
                cancelado=f["control"] == "cancelar", enviados=f["enviados"], fallidos=f["fallidos"],
                velocidad_mps=f["ritmo"], segundo=f["segundo"])


def consultar(jid=None):
    if not habilitada:
        return {}
    with db.conectar_rapido() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM snw_despachos WHERE " + ("id=%s" if jid else "estado='en_proceso' ORDER BY creado,id"),
                    (jid,) if jid else ())
        return {fila["id"]: _leer(fila) for fila in cur.fetchall()}


def controlar(jid, orden):
    with db.conectar_rapido() as conn, conn.cursor() as cur:
        cur.execute("UPDATE snw_despachos SET control=%s WHERE id=%s AND base_activa IS NOT NULL"
                    " AND control<>'cancelar'", (orden, jid))
        if not cur.rowcount:
            cur.execute("SELECT control FROM snw_despachos WHERE id=%s AND base_activa IS NOT NULL", (jid,))
            if (cur.fetchone() or {}).get("control") != orden:
                raise HTTPException(409, detail="El envío ya terminó o se está cancelando.")
        conn.commit()


def iniciar(jid, pid):
    with db.conectar_rapido() as conn, conn.cursor() as cur:
        cur.execute("UPDATE snw_despacho_turnos t JOIN snw_despachos j ON j.id=t.job_id"
                    " SET t.estado='iniciado' WHERE t.job_id=%s AND t.paciente_id=%s"
                    " AND t.estado='pendiente' AND j.control='activo' AND j.base_activa IS NOT NULL", (jid, pid))
        ok = cur.rowcount == 1
        conn.commit()
        return ok


def terminar_turno(jid, pid, estado):
    with db.conectar_rapido() as conn, conn.cursor() as cur:
        cur.execute("UPDATE snw_despacho_turnos SET estado=%s WHERE job_id=%s AND paciente_id=%s"
                    " AND estado IN ('pendiente','iniciado')", (estado, jid, pid))
        conn.commit()


def destinatarios(jid, job, tabla, renderizar, lote):
    ultimo = -1
    while True:
        with db.conectar_rapido() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT t.paciente_id,t.huella,p.nombre,p.apellido,p.telefono FROM snw_despacho_turnos t"
                        f" LEFT JOIN {tabla} p ON p.id=t.paciente_id WHERE t.job_id=%s AND t.estado='pendiente'"
                        " AND t.paciente_id>%s ORDER BY t.paciente_id LIMIT %s", (jid, ultimo, lote))
            filas = cur.fetchall()
        if not filas:
            return
        for p in filas:
            ultimo = p["paciente_id"]
            tel = normalizar_telefono(p["telefono"] or "")
            if not tel or huella_telefono(tel) != p["huella"]:
                terminar_turno(jid, ultimo, "error")
                job["fallidos"] += 1
                continue
            variables = {k: p[k] or "" for k in ("nombre", "apellido")}
            yield dict(id=ultimo, telefono=tel, nombre=" ".join(variables.values()).strip(),
                       mensaje=renderizar(job["plantilla"]["texto"], variables), variables=variables)


def _pulso(jid, job, fin, api):
    while not fin.wait(.5):
        try:
            with db.conectar_rapido() as conn, conn.cursor() as cur:
                ahora = time.monotonic()
                cur.execute("UPDATE snw_despachos SET enviados=%s,fallidos=%s,ritmo=%s,segundo=%s WHERE id=%s",
                            (job["enviados"], job["fallidos"], api._ritmo_job_10s(job, ahora),
                             api._aceptados_job_ultimo_segundo(job, ahora), jid))
                cur.execute("SELECT control FROM snw_despachos WHERE id=%s", (jid,))
                control = cur.fetchone()["control"]
                conn.commit()
            job["pausado"] = control == "pausa"
            if control == "cancelar":
                job["cancelado"] = True
        except Exception as exc:
            job["cancelado_motivo"] = "No se pudo consultar el control del envío."
            job["cancelado"] = True
            job["fallo_control"] = True
            db.log_error("Control de campaña interrumpido", exc, solo_tipo=True)
            return


def ejecutar(jid, api):
    # El candado se mantiene en una conexión dedicada sin transacciones abiertas.
    with db.conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        cur.execute("SELECT GET_LOCK(%s,0) AS ok", ("snw-despacho-"+jid,))
        if not cur.fetchone()["ok"]:
            return
        cur.execute("SELECT * FROM snw_despachos WHERE id=%s AND base_activa IS NOT NULL", (jid,))
        fila = cur.fetchone()
        if not fila or fila["control"] == "pausa":
            return
        job = _leer(fila)
        job.pop("segundo")
        job.pop("velocidad_mps")
        job.update(errores=[], aceptados_ultimos=[], detalle="", actual="", durable=True)
        cur.execute("SELECT estado,COUNT(*) AS n FROM snw_despacho_turnos WHERE job_id=%s GROUP BY estado", (jid,))
        totales = {f["estado"]: f["n"] for f in cur.fetchall()}
        job.update(enviados=totales.get("enviado", 0), fallidos=totales.get("error", 0))
        fin = threading.Event()
        pulso = threading.Thread(target=_pulso, args=(jid, job, fin, api), daemon=True)
        try:
            if totales.get("iniciado"):
                raise RuntimeError("Quedaron solicitudes sin confirmación. Revisar en Meta antes de reenviar.")
            cfg = db.config_all(refresh=True)
            tabla = job["tabla_area"] or db.tabla_pacientes(job["ambiente"])
            if not tabla_valida(tabla) and tabla != "reservo_lista_pacientes":
                raise ValueError("Tabla de envío inválida")
            plantilla = next((p for p in api.leer_plantillas() if p["id"] == job["plantilla"]["id"]), None)
            if (not plantilla or firma(plantilla) != json.loads(fila["datos"])["firma"]
                    or plantilla.get("whatsapp_template_status") != "APPROVED"
                    or api._aprobacion_plantilla(plantilla) in ("pendiente", "rechazada")
                    or cfg.get("metodo_envio") != "api_oficial"):
                raise ValueError("Plantilla o canal modificado")
            job["plantilla"] = plantilla
            job["destinatarios"] = destinatarios(jid, job, tabla, api.renderizar_mensaje, valor(cfg, "envio_lote"))
            canal = api.obtener_canal(cfg, job["emisor"]["phoneNumberId"])
            if api._restriccion_envio_desarrollo(job["ambiente"], job["tabla_area"]):
                raise RuntimeError("El entorno ya no permite usar la base de envío")
            if not isinstance(canal, api.MotorApiOficial) or not canal.disponible() or not api._emisor_vigente(job["emisor"]):
                raise RuntimeError("Canal no disponible")
            pulso.start()
            with api.accion_de_error("procesar campaña", captura_independiente=True), api.procesamiento("envio"):
                api._procesar_job_api_concurrente(jid, canal, job)
        except Exception as exc:
            db.log_error(f"Revisar despacho {jid}: fallo o respuesta sin confirmar", exc, solo_tipo=True)
            job.update(estado="error", detalle="Verifica la plantilla, el canal y los resultados en Meta.")
        finally:
            fin.set()
            if pulso.is_alive():
                pulso.join()
        if job.get("fallo_control"):
            job.update(estado="error", detalle=job["cancelado_motivo"])
        if (deteniendo.is_set() or job.get("cedido")) and not job["cancelado"] and job["estado"] != "error":
            # El siguiente proceso recalcula contadores y continúa los pendientes.
            return
        # Cierre atómico. Si cae MySQL antes del commit, se recupera desde
        # los turnos confirmados, sin repetir un POST cuyo resultado se desconoce.
        conn.begin()
        cur.execute("SELECT estado, COUNT(*) AS n FROM snw_despacho_turnos WHERE job_id=%s GROUP BY estado", (jid,))
        conteo = {f["estado"]: f["n"] for f in cur.fetchall()}
        enviados, fallidos = conteo.get("enviado", 0), conteo.get("error", 0)
        if conteo.get("iniciado"):
            job.update(estado="error", detalle="Resultado incierto. Comprueba la entrega en Meta antes de reenviar.")
            tabla = job["tabla_area"] or db.tabla_pacientes(job["ambiente"])
            if not tabla_valida(tabla) and tabla != "reservo_lista_pacientes":
                raise ValueError("Tabla de envío inválida")
            cur.execute(f"SELECT p.id,p.telefono,t.huella FROM {tabla} p JOIN snw_despacho_turnos t"
                        " ON t.paciente_id=p.id WHERE t.job_id=%s AND t.estado='iniciado' FOR UPDATE", (jid,))
            for p in cur.fetchall():
                tel = normalizar_telefono(p["telefono"] or "")
                if tel and huella_telefono(tel) == p["huella"]:
                    cur.execute(f"UPDATE {tabla} SET estado='error' WHERE id=%s AND estado='pendiente'", (p["id"],))
        if job.get("programado_id"):
            final = {"completado": "enviado", "cancelado": "cancelado"}.get(job["estado"], "error")
            cur.execute("UPDATE envios_programados SET estado=%s,motivo=%s WHERE id=%s AND job_id=%s",
                        (final, job["detalle"][:255], job["programado_id"], jid))
        cur.execute("UPDATE envios SET estado=%s,enviados=%s,fallidos=%s WHERE id=%s",
                    (job["estado"], enviados, fallidos, job["envio_id"]))
        datos = json.loads(fila["datos"])
        datos["detalle"] = job["detalle"][:255]
        cur.execute("UPDATE snw_despachos SET estado=%s,base_activa=NULL,enviados=%s,fallidos=%s,"
                    " datos=%s,ritmo=0,segundo=0 WHERE id=%s",
                    (job["estado"], enviados, fallidos, json.dumps(datos), jid))
        conn.commit()


async def loop(api):
    activos = {}
    limpieza = 0
    pool = ThreadPoolExecutor(max_workers=4)
    try:
        while not deteniendo.is_set():
            try:
                for jid, futuro in list(activos.items()):
                    if futuro.done():
                        del activos[jid]
                        futuro.result()
                if time.monotonic() >= limpieza:
                    limpieza = time.monotonic() + 3600
                    await asyncio.to_thread(_limpiar)
                for jid, job in (await asyncio.to_thread(consultar)).items():
                    if jid not in activos and len(activos) < 4 and not job["pausado"]:
                        activos[jid] = pool.submit(ejecutar, jid, api)
            except Exception as exc:
                db.log_error("Worker de campañas", exc, solo_tipo=True)
            await asyncio.sleep(1)
    finally:
        deteniendo.set()
        await asyncio.to_thread(pool.shutdown, cancel_futures=True)


def _limpiar():
    with db.conectar() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM snw_despacho_turnos WHERE estado<>'iniciado' AND job_id IN"
                    " (SELECT id FROM snw_despachos WHERE base_activa IS NULL) LIMIT 2000")
        cur.execute("DELETE FROM snw_despachos WHERE base_activa IS NULL"
                    " AND actualizado < NOW()-INTERVAL 7 DAY AND NOT EXISTS"
                    " (SELECT 1 FROM snw_despacho_turnos t WHERE t.job_id=snw_despachos.id) LIMIT 500")
        conn.commit()
