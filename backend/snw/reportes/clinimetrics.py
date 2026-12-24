"""Gastos por emisor y día de Meta y cola de revisiones de CliniMetrics."""
import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import http.client
import json
import ssl
from pathlib import Path

from db import conectar, log_error
from . import clinimetrics_http as api, pricing_meta

ZONA = pricing_meta.ZONA
CLAVE = "clinimetrics_config"
TOKEN = "clinimetrics_token"
BASE = {"activo": False, "url": "", "minutos": 15, "desde": None, "cambio": None,
        "clinicas": {"SMPT":"1", "VS":"2", "MS":"3"}}


def hoy():
    return datetime.now(ZONA).date()


def inicio_disponible():
    # Días completos, sin pedir la fracción vencida del día de hace un año.
    return hoy() - timedelta(days=364)


def preparar():
    with conectar() as conn, conn.cursor() as cur:
        for sql in Path(__file__).with_suffix(".sql").read_text(encoding="utf8").split(";"):
            if sql.strip():
                cur.execute(sql)
        cur.execute("INSERT IGNORE INTO configuracion(clave,valor) VALUES (%s,%s)", (CLAVE,json.dumps(BASE)))
        cur.execute("UPDATE cm_grupos SET estado='revision',error='FUENTE_LOCAL_ANTERIOR',sucio=0"
                    " WHERE origen<>'Meta' AND estado IN ('pendiente','procesando','reintento','error')")
        conn.commit()


def leer(cur, bloqueo=False):
    cur.execute("SELECT clave,valor FROM configuracion WHERE clave IN (%s,%s)" +
                (" FOR UPDATE" if bloqueo else ""), (CLAVE,TOKEN))
    valores = {r["clave"]: r["valor"] for r in cur.fetchall()}
    return {**BASE, **json.loads(valores.get(CLAVE) or "{}")}, valores.get(TOKEN)


def hash_json(datos):
    return hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()


def numero(valor):
    texto = format(Decimal(valor), "f")
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def encolar(cur, tipo, desde, hasta, centro=None):
    cfg, _ = leer(cur)
    centros = [centro] if centro else sorted(cfg["clinicas"])
    cur.executemany("INSERT INTO cm_meta_tareas(tipo,centro,desde,hasta,siguiente)"
                    " VALUES (%s,%s,%s,%s,%s)", [(tipo,c,desde,hasta,desde) for c in centros])
    return cur.lastrowid


def _registrar_meta(cur, centro, dia, emisor, moneda, cantidad, importe, cfg):
    # Una corrección del volumen o del importe conserva la referencia original.
    ref = "snw-meta-" + hash_json([emisor, dia])
    cur.execute("SELECT * FROM cm_grupos WHERE referencia=%s", (ref,))
    previo = cur.fetchone()
    if not importe and not previo:
        return
    if previo and (previo["centro"] != centro or previo["moneda"] != moneda):
        raise pricing_meta.ErrorMeta("Cambio de clínica o moneda para un gasto existente")
    if cantidad > 2147483647 or importe >= 10**16 or importe != importe.quantize(Decimal("0.00000001")):
        raise pricing_meta.ErrorMeta("Importe o volumen fuera de precisión")
    cambio = None
    if moneda == "USD":
        cambio = (previo or {}).get("cambio") or Decimal(cfg["cambio"] or "0")
        if not cambio:
            raise pricing_meta.ErrorMeta("Configura los pesos por dólar para esta WABA")
    with localcontext() as ctx:
        ctx.prec = 48
        pesos = importe * (cambio or 1)
        total = pesos.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        precision = Decimal("0.0000000001")
        unidad = (pesos / cantidad).quantize(precision, rounding=ROUND_HALF_UP) if cantidad else Decimal(0)
        if cantidad and (unidad*cantidad).quantize(Decimal("1"), rounding=ROUND_HALF_UP) != total:
            unidad = (total / cantidad).quantize(precision, rounding=ROUND_HALF_UP)
    if unidad >= 10**14 or total >= 10**19:
        raise pricing_meta.ErrorMeta("Importe fuera del contrato de CliniMetrics")
    if previo and previo["original"] == importe and previo["cantidad"] == cantidad:
        return
    cur.execute("SELECT 1 FROM cm_grupos WHERE centro=%s AND fecha=%s AND origen<>'Meta'"
                " AND (aceptados>0 OR revision>0) LIMIT 1", (centro,dia))
    conflicto = bool(cur.fetchone())
    cur.execute("INSERT INTO cm_grupos(referencia,centro,origen,fecha,categoria,moneda,original,cambio,"
                "unitario,cantidad,total,estado,error,sucio)"
                " VALUES (%s,%s,'Meta',%s,'Todas',%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                " ON DUPLICATE KEY UPDATE original=VALUES(original),unitario=VALUES(unitario),"
                " cantidad=VALUES(cantidad),total=VALUES(total),sucio=VALUES(sucio)",
                (ref,centro,dia,moneda,importe,cambio,unidad,cantidad,total,
                 "revision" if conflicto else "pendiente","HISTORICO_LOCAL" if conflicto else None,
                 int(not conflicto)))


def construir(g, cantidad, clinica):
    with localcontext() as ctx:
        ctx.prec = 48
        total = str((g["unitario"]*cantidad).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    return dict(clinic=clinica,reference=g["referencia"],revision=g["revision"]+1,
                effective_date=g["fecha"].isoformat(),messages=cantidad,unit_cost=numero(g["unitario"]),
                currency="CLP",estimate=total,cut_amount="0",payable=total)


def _recalcular(cur, cfg):
    cur.execute("SELECT g.*,g.cantidad n"
                " FROM cm_grupos g WHERE origen='Meta' AND sucio=1 AND estado NOT IN ('error','reintento','procesando','revision')"
                " AND (revision=0 OR estado<>'pendiente') ORDER BY fecha,referencia LIMIT 100")
    filas = cur.fetchall()
    for g in filas:
        ref = g["referencia"]
        clinica = cfg["clinicas"].get(g["centro"])
        payload = construir(g,g["n"],clinica)
        firma = hash_json({k:v for k,v in payload.items() if k!="revision"})
        error = None
        if not clinica:
            error = "UNMAPPED"
        elif g["clinica"] and g["clinica"] != clinica:
            error = "CAMBIO_CLINICA"
        elif not g["n"] or payload["estimate"]=="0":
            error = "TOTAL_CERO" if g["revision"] else "SUBPESO"
        elif len(payload["unit_cost"].partition(".")[2])>10 or len(payload["unit_cost"].partition(".")[0])>14 or len(payload["estimate"])>19:
            error = "PRECISION"
        if error:
            cur.execute("UPDATE cm_grupos SET cantidad=%s,total=%s,sucio=0,estado=%s,error=%s WHERE referencia=%s",
                        (g["n"],payload["estimate"],"pendiente" if error=="SUBPESO" else "revision",error,ref))
            continue
        if g["revision"]:
            cur.execute("SELECT huella FROM cm_cola WHERE referencia=%s AND revision=%s",(ref,g["revision"]))
            if cur.fetchone()["huella"]==firma:
                cur.execute("UPDATE cm_grupos SET sucio=0 WHERE referencia=%s",(ref,))
                continue
        cur.execute("INSERT INTO cm_cola(referencia,revision,contenido,huella) VALUES (%s,%s,%s,%s)",
                    (ref,payload["revision"],json.dumps(payload,sort_keys=True),firma))
        cur.execute("UPDATE cm_grupos SET cantidad=%s,total=%s,clinica=%s,revision=%s,estado='pendiente',"
                    " sucio=0,error=NULL WHERE referencia=%s",(g["n"],payload["estimate"],clinica,payload["revision"],ref))
    return len(filas)

def _despachar(conn, cur, cfg, secreto):
    cur.execute("SELECT c.*,g.centro,g.clinica FROM cm_cola c JOIN cm_grupos g ON g.referencia=c.referencia AND g.revision=c.revision"
                " WHERE g.origen='Meta' AND c.estado IN ('pendiente','procesando','reintento') AND g.estado<>'revision'"
                " AND (c.proximo IS NULL OR c.proximo<=UTC_TIMESTAMP()) ORDER BY c.id LIMIT 1")
    fila = cur.fetchone()
    if not fila:
        return False
    ref = fila["referencia"]
    if cfg["clinicas"].get(fila["centro"]) != fila["clinica"]:
        cur.execute("UPDATE cm_grupos SET estado='revision',error='DESTINO_MODIFICADO' WHERE referencia=%s",(ref,))
        conn.commit()
        return True
    cur.execute("UPDATE cm_cola SET estado='procesando',intentos=intentos+1,intento=UTC_TIMESTAMP() WHERE id=%s",
                (fila["id"],))
    cur.execute("UPDATE cm_grupos SET estado='procesando' WHERE referencia=%s",(ref,))
    conn.commit()
    try:
        token = api.cifrador().decrypt(secreto.encode()).decode()
    except Exception:
        estado,error,ident = "error","CREDENCIAL",None
    else:
        try:
            estado,error,ident = api.peticion(cfg["url"],fila["contenido"],token)
        except (ValueError, ssl.SSLError):
            estado,error,ident = "error","DESTINO_TLS",None
        except (OSError,http.client.HTTPException):
            estado,error,ident = "reintento","CONEXION",None
    if estado=="reintento" and fila["intentos"]>=7:
        estado="error"
    espera = min(3600,60*2**min(fila["intentos"],6)) if estado=="reintento" else None
    cur.execute("UPDATE cm_cola SET estado=%s,error=%s,movimiento=%s,proximo=DATE_ADD(UTC_TIMESTAMP(),INTERVAL %s SECOND)"
                " WHERE id=%s",(estado,error,ident,espera,fila["id"]))
    exito = estado=="sincronizado"
    enviado = json.loads(fila["contenido"])
    cur.execute("UPDATE cm_grupos SET estado=%s,error=%s,movimiento=COALESCE(%s,movimiento),"
                " sincronizado=IF(%s,UTC_TIMESTAMP(),sincronizado),aceptados=IF(%s,%s,aceptados),"
                " importe_aceptado=IF(%s,%s,importe_aceptado) WHERE referencia=%s",
                (estado,error,ident,exito,exito,enviado["messages"],exito,enviado["estimate"],ref))
    cur.execute("UPDATE cm_control SET conexion=%s,ultima=IF(%s,UTC_TIMESTAMP(),ultima) WHERE id=1",
                (error or "AUTENTICADO",exito))
    conn.commit()
    return True


def _paso(conn, cur, snw):
    cfg,secreto = leer(cur)
    if not cfg["activo"]:
        return False
    if _recalcular(cur,cfg):
        conn.commit()
        return True
    if _despachar(conn,cur,cfg,secreto):
        return True
    cur.execute("SELECT * FROM cm_meta_tareas WHERE estado IN ('pendiente','procesando') ORDER BY id LIMIT 1")
    tarea = cur.fetchone()
    if not tarea:
        cur.execute("SELECT marca FROM cm_control WHERE id=1 AND (proxima IS NULL OR proxima<=UTC_TIMESTAMP())")
        control = cur.fetchone()
        if not control:
            return False
        desde = date.fromisoformat(cfg["desde"])
        cur.execute("SELECT 1 FROM cm_meta_tareas WHERE tipo='auto' LIMIT 1")
        if cur.fetchone() and control["marca"]:
            desde = max(desde, control["marca"].date() - timedelta(days=2))
        encolar(cur,"auto",max(desde,inicio_disponible()),hoy())
        cur.execute("UPDATE cm_control SET marca=%s,proxima=DATE_ADD(UTC_TIMESTAMP(),INTERVAL %s MINUTE) WHERE id=1",
                    (hoy(),cfg["minutos"]))
        conn.commit()
        return True

    centro = tarea["centro"]
    desde = tarea["siguiente"]
    hasta = min(tarea["hasta"], desde + timedelta(days=6))
    conn.commit()
    try:
        if centro not in cfg["clinicas"]:
            raise pricing_meta.ErrorMeta("Falta referencia de clínica")
        emisor, moneda, totales = pricing_meta.consultar(centro, desde, hasta)
        for dia, (cantidad, importe) in totales.items():
            _registrar_meta(cur, centro, dia, emisor, moneda, cantidad, importe, cfg)
    except pricing_meta.ErrorMeta as exc:
        conn.rollback()
        cur.execute("UPDATE cm_meta_tareas SET estado='error',error=%s WHERE id=%s",
                    (str(exc)[:100],tarea["id"]))
        cur.execute("UPDATE cm_control SET error=%s WHERE id=1", (f"{centro}: {exc}"[:100],))
    else:
        cur.execute("UPDATE cm_meta_tareas SET siguiente=%s,estado=%s,revisados=revisados+%s,error=NULL WHERE id=%s",
                    (hasta+timedelta(days=1),"terminada" if hasta==tarea["hasta"] else "procesando",
                     sum(n for n,_ in totales.values()),tarea["id"]))
        cur.execute("UPDATE cm_control SET error=NULL WHERE id=1 AND NOT EXISTS"
                    " (SELECT 1 FROM cm_meta_tareas WHERE estado='error')")
    conn.commit()
    return True


def paso(snw):
    with conectar() as conn,conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK(CONCAT('cm:',MD5(DATABASE())),0) adquirido")
        if not cur.fetchone()["adquirido"]:
            return False
        # Conexión exclusiva no agrupada. El cierre libera GET_LOCK incluso si falla HTTP.
        try:
            return _paso(conn,cur,snw)
        except Exception:
            conn.rollback()
            cur.execute("UPDATE cm_control SET error='Error del proceso financiero. Revisa los registros.' WHERE id=1")
            conn.commit()
            raise


async def loop(snw):
    listo = False
    while True:
        try:
            if not listo:
                await asyncio.to_thread(preparar)
                listo = True
            activo = await asyncio.to_thread(paso,snw)
            await asyncio.sleep(0.4 if activo else 10)
        except Exception as exc:
            log_error("CliniMetrics: proceso financiero",exc,solo_tipo=True)
            await asyncio.sleep(60)
