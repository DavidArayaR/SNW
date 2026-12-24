"""Administración financiera. La credencial nunca forma parte del modelo de lectura."""
from datetime import date
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from db import conectar, auditoria_registrar
from snw.reportes import clinimetrics as cm
from snw.whatsapp.whatsapp_channels import catalogo_centros, codigo_centro_canonico


class Ajustes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    activo: bool
    url: str
    minutos: int = Field(ge=1, le=1440)
    desde: str | None
    cambio: str | None
    clinicas: dict[str,str]


class Rango(BaseModel):
    tipo: str = Field(pattern="^(manual|historico)$")
    desde: date | None = None
    hasta: date | None = None
    centro: str | None = None


def _exclusivo(cur):
    cur.execute("SELECT GET_LOCK(CONCAT('cm:',MD5(DATABASE())),2) adquirido")
    if not cur.fetchone()["adquirido"]:
        raise HTTPException(409,"Hay una operación en curso. Inténtalo en unos segundos.")


def _fecha(valor):
    return date.fromisoformat(valor) if valor else None


def _validar(body, antes, secreto):
    token = body.pop("token", "")
    try:
        a = Ajustes.model_validate(body)
        url = cm.api.validar_url(a.url) if a.url else ""
        if a.desde and _fecha(a.desde)>cm.hoy():
            raise ValueError()
        if a.cambio and (not re.fullmatch(r"[0-9]{1,8}(\.[0-9]{1,6})?",a.cambio) or cm.Decimal(a.cambio)<=0):
            raise ValueError()
        if not isinstance(token,str) or (token and not re.fullmatch(r"[!-~]{32,4096}",token)):
            raise HTTPException(422,"Usa un token de 32 a 4096 caracteres sin espacios.")
        catalogo = catalogo_centros(incluir_inactivas=True)
        mapa = {}
        for codigo, valor in a.clinicas.items():
            codigo = codigo_centro_canonico(codigo)
            if codigo not in catalogo or codigo in mapa or not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}",valor):
                raise ValueError()
            mapa[codigo] = valor
        if len(set(v.casefold() for v in mapa.values())) != len(mapa):
            raise HTTPException(422,"Cada clínica requiere una referencia distinta.")
    except (ValueError,ValidationError):
        raise HTTPException(422,"Revisa la URL HTTPS, fechas, frecuencia, cambio y referencias de clínicas.") from None
    if url != antes["url"]:
        secreto = None  # nunca reenviar la credencial anterior a un host distinto
    if token:
        try:
            secreto = cm.api.cifrador().encrypt(token.encode()).decode()
        except Exception:
            raise HTTPException(503,"No está disponible la clave local de cifrado de SNW.") from None
    if a.activo and not (url and secreto and a.desde and mapa):
        raise HTTPException(422,"Completa URL, token, fecha inicial y al menos una clínica.")
    return {**a.model_dump(),"url":url,"clinicas":mapa}, secreto or ""


def registrar(permiso):
    router = APIRouter(prefix="/api/clinimetrics",tags=["CliniMetrics"],dependencies=[Depends(permiso)])

    @router.get("/config")
    def configuracion():
        with conectar() as conn, conn.cursor() as cur:
            cfg,secreto = cm.leer(cur)
        return {**cfg,"token_guardado":bool(secreto),"centros":catalogo_centros(incluir_inactivas=True)}

    @router.put("/config")
    def guardar(body:dict, sesion:dict=Depends(permiso)):
        with conectar() as conn, conn.cursor() as cur:
            _exclusivo(cur)
            antes,secreto = cm.leer(cur,True)
            nuevo,cifrado = _validar(body,antes,secreto)
            cambios = [k for k in nuevo if nuevo[k]!=antes[k]]
            if secreto!=cifrado:
                cambios.append("credencial")
            cur.executemany("INSERT INTO configuracion(clave,valor) VALUES (%s,%s)"
                            " ON DUPLICATE KEY UPDATE valor=VALUES(valor)",
                            [(cm.CLAVE,json.dumps(nuevo)),(cm.TOKEN,cifrado)])
            cur.execute("UPDATE cm_control SET proxima=NULL,conexion=NULL,marca=IF(%s,NULL,marca) WHERE id=1",
                        ("desde" in cambios or "clinicas" in cambios,))
            cur.execute("UPDATE cm_grupos SET estado=IF(revision=0,'pendiente','sincronizado'),sucio=1,error=NULL"
                        " WHERE (revision=0 AND error='UNMAPPED') OR error='CAMBIO_CLINICA'")
            cur.execute("UPDATE cm_grupos SET estado='pendiente',error=NULL WHERE error='DESTINO_MODIFICADO'")
            conn.commit()
        auditoria_registrar(sesion["usuario"],"cm_config","CliniMetrics",", ".join(cambios))
        return {"ok":True}

    @router.post("/probar")
    def probar():
        with conectar() as conn, conn.cursor() as cur:
            cfg,_ = cm.leer(cur)
            try:
                ok = cm.api.peticion(cfg["url"])
            except Exception:
                ok = False
            cur.execute("UPDATE cm_control SET conexion=%s WHERE id=1",("RUTA_ACCESIBLE" if ok else "SIN_CONEXION",))
            conn.commit()
        if not ok:
            raise HTTPException(502,"No se pudo comprobar la ruta HTTPS. Verifica la URL y OPTIONS.")
        return {"mensaje":"Ruta accesible. OPTIONS no verifica el token ni crea gastos."}

    @router.post("/sincronizar",status_code=202)
    def sincronizar(body:Rango, sesion:dict=Depends(permiso)):
        with conectar() as conn,conn.cursor() as cur:
            cfg,_ = cm.leer(cur,True)
            if not cfg["activo"]:
                raise HTTPException(409,"Activa la integración antes de sincronizar.")
            centro = codigo_centro_canonico(body.centro) or None
            if centro and centro not in cfg["clinicas"]:
                raise HTTPException(422,"Configura la referencia de esta clínica en CliniMetrics.")
            desde = body.desde or (_fecha(cfg["desde"]) if body.tipo=="historico" else cm.hoy())
            hasta = body.hasta or cm.hoy()
            if not desde or not desde<=hasta<=cm.hoy():
                raise HTTPException(422,"Revisa las fechas de sincronización.")
            if desde < cm.inicio_disponible():
                raise HTTPException(422,f"Elige una fecha desde {cm.inicio_disponible()} para consultar Meta.")
            ident = cm.encolar(cur,body.tipo,desde,hasta,centro)
            conn.commit()
        auditoria_registrar(sesion["usuario"],"cm_sync",str(ident),body.tipo)
        return {"id":ident}

    @router.post("/reintentar")
    def reintentar(referencia:str|None=None,sesion:dict=Depends(permiso)):
        with conectar() as conn,conn.cursor() as cur:
            _exclusivo(cur)
            cfg,_ = cm.leer(cur)
            if not cfg["activo"]:
                raise HTTPException(409,"Integración desactivada.")
            cur.execute("UPDATE cm_grupos g JOIN cm_cola c ON c.referencia=g.referencia AND c.revision=g.revision"
                        " SET g.estado='pendiente',c.estado='pendiente',c.proximo=NULL,g.error=NULL"
                        " WHERE g.origen='Meta' AND c.estado IN ('error','reintento','revision') AND g.error NOT IN ('CAMBIO_DE_GRUPO','CAMBIO_CLINICA','TOTAL_CERO')"
                        " AND (%s IS NULL OR g.referencia=%s)",(referencia,referencia))
            cantidad=cur.rowcount
            if not referencia:
                cur.execute("UPDATE cm_meta_tareas SET estado='pendiente',error=NULL WHERE estado='error'")
                cantidad += cur.rowcount
            conn.commit()
        auditoria_registrar(sesion["usuario"],"cm_reintento",referencia or "todos")
        return {"actualizado":bool(cantidad)}

    @router.get("/estado")
    def estado(centro:str|None=None,estado:str|None=None,desde:date|None=None,hasta:date|None=None,
               pagina:int=Query(1,ge=1,le=1000000)):
        filtros, args = [], []
        for condicion,valor in (("centro=%s",centro),("estado=%s",estado),("fecha>=%s",desde),("fecha<=%s",hasta)):
            if valor:
                filtros.append(condicion)
                args.append(valor)
        where = " WHERE "+" AND ".join(filtros) if filtros else ""
        with conectar() as conn,conn.cursor() as cur:
            cur.execute("SELECT ultima,proxima,conexion,error FROM cm_control WHERE id=1")
            control=cur.fetchone()
            cur.execute("SELECT COUNT(*) total,SUM(estado='sincronizado') sincronizados,"
                        " SUM(estado IN ('pendiente','reintento','procesando')) pendientes,"
                        " SUM(estado='error') errores,SUM(estado='revision') revision,SUM(aceptados) mensajes,"
                        " CAST(SUM(importe_aceptado) AS CHAR) importe,"
                        " CAST(SUM(IF(origen='Meta' AND COALESCE(error,'')<>'HISTORICO_LOCAL',"
                        " total-importe_aceptado,0)) AS CHAR) por_enviar FROM cm_grupos"+where, args)
            resumen=cur.fetchone()
            cur.execute("SELECT referencia,centro,fecha,origen,categoria,cantidad,CAST(unitario AS CHAR) unitario,"
                        " CAST(total AS CHAR) total,estado,revision,sincronizado,error FROM cm_grupos"+where+
                        " ORDER BY fecha DESC,referencia LIMIT 25 OFFSET %s",(*args,(pagina-1)*25))
            grupos=cur.fetchall()
            cur.execute("SELECT motivo,centro,COUNT(*) cantidad FROM cm_mensajes WHERE motivo IS NOT NULL"
                        " AND motivo<>'EXCLUIDO' GROUP BY motivo,centro")
            motivos=cur.fetchall()
            cur.execute("SELECT id,tipo,centro,desde,hasta,estado,revisados,error FROM cm_meta_tareas"
                        " ORDER BY estado='error' DESC,id DESC LIMIT 10")
            tareas=cur.fetchall()
        return dict(control=control,resumen=resumen,grupos=grupos,motivos=motivos,tareas=tareas)

    @router.get("/grupos/{referencia}")
    def detalle(referencia:str):
        with conectar() as conn,conn.cursor() as cur:
            cur.execute("SELECT centro,origen,categoria,moneda,CAST(original AS CHAR) original,"
                        " CAST(cambio AS CHAR) cambio,clinica,movimiento,error,creado FROM cm_grupos WHERE referencia=%s",
                        (referencia,))
            grupo=cur.fetchone()
            if not grupo:
                raise HTTPException(404,"Grupo no disponible.")
            cur.execute("SELECT revision,estado,intentos,intento,proximo,error,movimiento,contenido FROM cm_cola"
                        " WHERE referencia=%s ORDER BY revision DESC",(referencia,))
            historial = cur.fetchall()
            cur.execute("SELECT log_id FROM cm_mensajes WHERE referencia=%s ORDER BY log_id LIMIT 100",(referencia,))
            return {"grupo":grupo,"historial":historial,"registros":[r["log_id"] for r in cur.fetchall()]}

    return router
