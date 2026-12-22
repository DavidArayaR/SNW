"""Libro de entregas y cola de CliniMetrics. Un lote por transacción."""
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import http.client
import json
import ssl
from pathlib import Path
from zoneinfo import ZoneInfo

from db import conectar, log_error
from snw.pacientes.telefono import normalizar_telefono
from snw.whatsapp.whatsapp_channels import codigo_centro_canonico
from . import clinimetrics_http as api, costos
from .service_pricing import clasificar_entregas_servicio

ZONA = ZoneInfo("America/Santiago")
LOTE = 500
CLAVE = "clinimetrics_config"
TOKEN = "clinimetrics_token"
BASE = {"activo": False, "url": "", "minutos": 15, "desde": None, "cambio": None,
        "clinicas": {"SMPT":"1", "VS":"2", "MS":"3"}}


def hoy():
    return datetime.now(ZONA).date()


def preparar():
    with conectar() as conn, conn.cursor() as cur:
        for sql in Path(__file__).with_suffix(".sql").read_text(encoding="utf8").split(";"):
            if sql.strip():
                cur.execute(sql)
        cur.execute("INSERT IGNORE INTO configuracion(clave,valor) VALUES (%s,%s)", (CLAVE,json.dumps(BASE)))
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


def encolar(cur, tipo, desde=None, hasta=None, centro=None, marca=None):
    cur.execute("INSERT INTO cm_tareas(tipo,desde,hasta,centro,marca,limite,maximo)"
                " SELECT %s,%s,%s,%s,%s,CURRENT_TIMESTAMP(6),COALESCE(MAX(id),0) FROM log_envios",
                (tipo,desde,hasta,centro,marca))
    return cur.lastrowid


def _pagina(cur, tarea):
    filtro = "l.id>%s AND l.id<=%s"
    args = [tarea["ultimo"], tarea["maximo"]]
    if tarea["tipo"] == "pendientes":
        filtro += " AND l.id IN (SELECT log_id FROM cm_mensajes WHERE motivo IN ('TARIFA','CAMBIO','EMISOR','CATEGORIA'))"
    elif tarea["marca"]:
        filtro += " AND l.cm_modificado BETWEEN %s AND %s"
        args.extend([tarea["marca"], tarea["limite"]])
    else:
        # Incluir también la fecha anterior de una corrección.
        filtro += (" AND (COALESCE(l.cm_fecha,l.entregado_en,l.fecha_hora) BETWEEN %s AND %s"
                   " OR l.id IN (SELECT log_id FROM cm_mensajes WHERE fecha BETWEEN %s AND %s))")
        args.extend([tarea["desde"], datetime.combine(tarea["hasta"],datetime.max.time()),
                     tarea["desde"], tarea["hasta"]])
    if tarea["centro"]:
        filtro += " AND COALESCE(NULLIF(l.centro_codigo,''),e.centro_codigo) IN (%s,%s)"
        args.extend([tarea["centro"], "MVYS" if tarea["centro"]=="VS" else tarea["centro"]])
    cur.execute(
        "SELECT l.id,l.envio_id,l.wa_phone_id,l.whatsapp_message_id,l.plantilla_clave,"
        " l.precio_categoria,l.precio_unitario,l.precio_moneda,l.precio_tarifa_fecha,l.cm_precio,l.cm_categoria,"
        " COALESCE(NULLIF(l.centro_codigo,''),e.centro_codigo) centro,l.estado_envio,l.estado_whatsapp,"
        " COALESCE(l.cm_fecha,l.entregado_en,l.fecha_hora) fecha,l.numero_telefono,l.tabla_pacientes,"
        " l.cm_prueba,e.base_datos,EXISTS(SELECT 1 FROM paciente_reagendar r WHERE r.log_envio_id=l.id"
        " AND r.modo_prueba=1) prueba_cita FROM log_envios l LEFT JOIN envios e ON e.id=l.envio_id"
        " WHERE " + filtro + " AND l.whatsapp_message_id IS NOT NULL AND l.whatsapp_message_id<>''"
        " AND l.plantilla_clave NOT IN ('respuesta','ajuste_manual') ORDER BY l.id LIMIT %s",
        (*args,LOTE))
    return cur.fetchall()


def elegible(f, pruebas, servicios):
    return (f["estado_envio"] == "enviado" and f["estado_whatsapp"] in ("delivered","read")
            and f["base_datos"] not in ("pacientes_dev","simulacion","desarrollo")
            and f["tabla_pacientes"] != "pacientes_dev" and not f["cm_prueba"] and not f["prueba_cita"]
            and (f["base_datos"] or (not f["envio_id"] and (f["plantilla_clave"] in servicios
                 or f["cm_categoria"] == "service")))
            and normalizar_telefono(f["numero_telefono"] or "") not in pruebas)


def _registrar(cur, filas, cfg, categorias, tarifas, pruebas, gratis, desde):
    if not filas:
        return
    servicios = {k for k,v in categorias.items() if v == "service"}
    unicos = {}
    for f in filas:
        h = hash_json(f["whatsapp_message_id"])
        if h not in unicos or elegible(f, pruebas, servicios):
            unicos[h] = f
    cur.execute("SELECT * FROM cm_mensajes WHERE huella IN (" + ",".join(["%s"]*len(unicos))+")",tuple(unicos))
    anteriores = {r["huella"]:r for r in cur.fetchall()}
    cambios, grupos, sucios, revisar = [], {}, set(), set()
    for h,f in unicos.items():
        previo = anteriores.get(h) or {}
        ref = previo.get("referencia")
        dia = f["fecha"].date()
        if desde and dia < desde and not previo:
            continue
        centro = codigo_centro_canonico(f["centro"])
        cat = f["cm_categoria"] or f["precio_categoria"] or categorias.get(f["plantilla_clave"])
        marca = f["cm_precio"]
        libre = f["id"] in gratis and cat == "service" and marca != "regular"
        fuente = [f[k] for k in ("precio_unitario","precio_moneda","precio_categoria","precio_tarifa_fecha")]
        firma = hash_json([centro,dia,f["envio_id"],f["wa_phone_id"],fuente,marca == "gratis" or libre,
                           f["cm_categoria"]])
        motivo = nueva = None
        if not elegible(f, pruebas, servicios):
            if not previo or previo["log_id"] != f["id"]:
                continue
            motivo = "EXCLUIDO"
        elif ref and previo["firma"] == firma:
            continue
        elif marca == "gratis" or libre:
            motivo = "GRATIS"
        elif not centro or not f["wa_phone_id"]:
            motivo = "EMISOR"
        elif (cat not in (*costos.CATEGORIAS, "service") or
              (f["precio_unitario"] is not None and f["precio_categoria"] and f["precio_categoria"] != cat)):
            motivo = "CATEGORIA"
        else:
            tarifa = costos.tarifa_para_fecha(tarifas,dia.isoformat(),estricta=True) or {}
            precio = costos.unitario(tarifa,cat,dia.isoformat(),marca=marca,precio=f["precio_unitario"])
            moneda = f["precio_moneda"] if f["precio_unitario"] is not None else tarifa.get("moneda")
            cambio = Decimal(cfg["cambio"]) if moneda=="USD" and cfg["cambio"] else None
            clp = costos.en_pesos(precio,moneda,cambio)
            if precio is None or moneda not in ("CLP","USD"):
                motivo = "TARIFA"
            elif not precio:
                motivo = "TARIFA"
            elif clp is None:
                motivo = "CAMBIO"
            else:
                origen = str(f["envio_id"] or "auto")
                nueva = "snw-" + hash_json([centro,origen,dia,f["wa_phone_id"],cat,moneda,numero(precio)])
                grupos[nueva] = (nueva,centro,origen,dia,cat,moneda,precio,cambio,clp)
        if ref and (previo["fecha"] != dia or (nueva and ref != nueva) or motivo in ("TARIFA","CAMBIO","EMISOR","CATEGORIA")):
            # No desplazar un gasto ya contabilizado a otra referencia a ciegas.
            revisar.add(ref)
            continue
        sucios.update(r for r in (ref,nueva) if r)
        cambios.append((h,f["id"],centro,dia,nueva,motivo,firma,cat))
    if cambios:
        cur.executemany("INSERT INTO cm_mensajes(huella,log_id,centro,fecha,referencia,motivo,firma,categoria)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE"
                        " log_id=VALUES(log_id),centro=VALUES(centro),fecha=VALUES(fecha),referencia=VALUES(referencia),"
                        " motivo=VALUES(motivo),firma=VALUES(firma),categoria=VALUES(categoria)", cambios)
    if grupos:
        cur.executemany("INSERT INTO cm_grupos(referencia,centro,origen,fecha,categoria,moneda,original,cambio,unitario)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE sucio=1",list(grupos.values()))
    for ref in sucios - grupos.keys():
        cur.execute("UPDATE cm_grupos SET sucio=1 WHERE referencia=%s",(ref,))
    for ref in revisar:
        cur.execute("UPDATE cm_grupos SET estado='revision',error='CAMBIO_DE_GRUPO',sucio=0 WHERE referencia=%s",(ref,))


def construir(g, cantidad, clinica):
    with localcontext() as ctx:
        ctx.prec = 48
        total = str((g["unitario"]*cantidad).quantize(Decimal("1"),rounding=ROUND_HALF_UP))
    return dict(clinic=clinica,reference=g["referencia"],revision=g["revision"]+1,
                effective_date=g["fecha"].isoformat(),messages=cantidad,unit_cost=numero(g["unitario"]),
                currency="CLP",estimate=total,cut_amount="0",payable=total)


def _recalcular(cur, cfg):
    cur.execute("SELECT g.*,(SELECT COUNT(*) FROM cm_mensajes m WHERE m.referencia=g.referencia) n"
                " FROM cm_grupos g WHERE sucio=1 AND estado NOT IN ('error','reintento','procesando','revision')"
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
                " WHERE c.estado IN ('pendiente','procesando','reintento') AND g.estado<>'revision'"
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
    cur.execute("UPDATE cm_grupos SET estado=%s,error=%s,movimiento=COALESCE(%s,movimiento),"
                " sincronizado=IF(%s,UTC_TIMESTAMP(),sincronizado),aceptados=IF(%s,cantidad,aceptados),"
                " importe_aceptado=IF(%s,total,importe_aceptado) WHERE referencia=%s",
                (estado,error,ident,exito,exito,exito,ref))
    cur.execute("UPDATE cm_control SET conexion=%s,ultima=IF(%s,UTC_TIMESTAMP(),ultima) WHERE id=1",
                (error or "AUTENTICADO",exito))
    conn.commit()
    return True


def _paso(conn, cur, snw):
    cfg,secreto = leer(cur)
    if not cfg["activo"]:
        return False
    cur.execute("SELECT * FROM cm_tareas WHERE estado IN ('pendiente','procesando') ORDER BY id LIMIT 1")
    tarea = cur.fetchone()
    if not tarea:
        if _recalcular(cur,cfg):
            conn.commit()
            return True
        cur.execute("SELECT marca FROM cm_control WHERE id=1 AND (proxima IS NULL OR proxima<=UTC_TIMESTAMP())")
        control = cur.fetchone()
        if control:
            marca = control["marca"] - timedelta(minutes=5) if control["marca"] else None
            encolar(cur,"auto",cfg["desde"],hoy(),marca=marca)
            encolar(cur,"pendientes")
            cur.execute("UPDATE cm_control SET proxima=DATE_ADD(UTC_TIMESTAMP(),INTERVAL %s MINUTE) WHERE id=1",
                        (cfg["minutos"],))
            conn.commit()
            return True
        return _despachar(conn,cur,cfg,secreto)
    filas = _pagina(cur,tarea)
    if filas:
        categorias = snw._categorias_por_clave()
        tarifas = snw._tarifas_guardadas(snw._moneda_cuenta(), exactas=True) or snw._tarifas_guardadas("USD",exactas=True)
        pruebas = snw._numeros_prueba_editables("produccion") | snw._numeros_prueba_editables("desarrollo")
        gratis = set()
        meses = {f["fecha"].replace(day=1,hour=0,minute=0,second=0,microsecond=0)
                 for f in filas if not f["cm_precio"] and (f["cm_categoria"] or f["precio_categoria"]
                                                            or categorias.get(f["plantilla_clave"]))=="service"}
        for mes in meses:
            claves = [k for k,v in categorias.items() if v=="service"]
            entregas = snw._entregas_servicio_costos(cur,claves,mes=mes)
            gratis.update(r["id"] for r,libre in clasificar_entregas_servicio(entregas) if libre)
        _registrar(cur,filas,cfg,categorias,tarifas,pruebas,gratis,tarea["desde"] if tarea["tipo"]=="auto" else None)
    fin = len(filas)<LOTE
    cur.execute("UPDATE cm_tareas SET estado=%s,ultimo=%s,revisados=revisados+%s WHERE id=%s",
                ("terminada" if fin else "procesando",filas[-1]["id"] if filas else tarea["ultimo"],len(filas),tarea["id"]))
    if fin and tarea["tipo"]=="auto":
        cur.execute("UPDATE cm_control SET marca=%s,error=NULL WHERE id=1",(tarea["limite"],))
    elif fin:
        cur.execute("UPDATE cm_control SET error=NULL WHERE id=1")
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
