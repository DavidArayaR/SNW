"""Lectura del gasto completo de un emisor, por día de Santiago."""
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
import json
import re
from zoneinfo import ZoneInfo

import httpx

from db import config_all
from snw.whatsapp.whatsapp_channels import listar_canales

ZONA = ZoneInfo("America/Santiago")


class ErrorMeta(Exception):
    """Solo mensajes controlados, sin cuerpos HTTP ni credenciales."""


def _get(cliente, ruta, params):
    try:
        respuesta = cliente.get(ruta, params=params)
        datos = respuesta.json(parse_float=Decimal)
    except httpx.HTTPError:
        raise ErrorMeta("Meta sin conexión") from None
    except ValueError:
        raise ErrorMeta("Meta devolvió una respuesta ilegible") from None
    if not isinstance(datos, dict):
        raise ErrorMeta("Formato de Meta inválido")
    if not respuesta.is_success or "error" in datos:
        error = datos.get("error")
        codigo = error.get("code") if isinstance(error, dict) else None
        detalle = f", código {codigo}" if type(codigo) is int else ""
        raise ErrorMeta(f"Meta HTTP {respuesta.status_code}{detalle}")
    return datos


def _puntos(cliente, ruta, params):
    cursores = set()
    for _ in range(100):
        pagina = _get(cliente, ruta, params)
        if not isinstance(pagina.get("data"), list):
            raise ErrorMeta("Faltan datos de costos de Meta")
        for nodo in pagina["data"]:
            if not isinstance(nodo, dict) or not isinstance(nodo.get("data_points"), list):
                raise ErrorMeta("Faltan intervalos de Meta")
            yield from nodo["data_points"]
        pag = pagina.get("paging") or {}
        if not isinstance(pag, dict) or not isinstance(pag.get("cursors") or {}, dict):
            raise ErrorMeta("Paginación inválida de Meta")
        if not pag.get("next"):
            return
        # No seguir URLs devueltas por terceros con el token de la clínica.
        cursor = (pag.get("cursors") or {}).get("after")
        if not isinstance(cursor, str) or not cursor or cursor in cursores:
            raise ErrorMeta("Paginación incompleta de Meta")
        cursores.add(cursor)
        params = dict(params, after=cursor)
    raise ErrorMeta("Demasiadas páginas de Meta")


def _telefono(valor):
    return re.sub(r"[+()\s-]", "", str(valor or ""))


def consultar(centro, desde, hasta):
    config = config_all()
    canal = next((c for c in listar_canales(config) if c["codigo"] == centro), None)
    if not canal or not canal["configured"]:
        raise ErrorMeta("Revisa la configuración del emisor de la clínica")
    version = config.get("wa_graph_version") or "v26.0"
    if not re.fullmatch(r"v[0-9]+\.[0-9]+", version):
        raise ErrorMeta("Versión Graph inválida")
    token = config[f"{centro}_WSP_ACCESS_TOKEN"].strip()
    waba = canal["wabaId"]
    numero = _telefono(canal["phoneNumber"])
    # Intervalos de media hora para evitar que el día de la WABA desplace
    # cargos entre fechas chilenas, incluso al cambiar el horario de verano.
    inicio = int(datetime.combine(desde, time.min, ZONA).timestamp())
    fin = int(datetime.combine(hasta + timedelta(days=1), time.min, ZONA).timestamp())
    fin = min(fin, int(datetime.now(ZONA).timestamp()))
    params = dict(start=inicio, end=fin, granularity="HALF_HOUR", dimensions='["PHONE"]',
                  metric_types='["VOLUME","COST"]', phone_numbers=json.dumps([numero]))
    totales, intervalos = {}, {}
    with httpx.Client(base_url=f"https://graph.facebook.com/{version}/",
                      headers={"Authorization": "Bearer " + token}, timeout=12,
                      follow_redirects=False) as cliente:
        cuenta = _get(cliente, waba, {"fields": "currency"})
        moneda = cuenta.get("currency")
        if moneda not in ("USD", "CLP"):
            raise ErrorMeta("Moneda de la WABA ausente o no admitida")
        for p in _puntos(cliente, waba + "/pricing_analytics", params):
            if not isinstance(p, dict) or _telefono(p.get("phone_number")) != numero:
                raise ErrorMeta("Meta devolvió otro emisor o ninguno")
            if p.get("cost") is None:
                raise ErrorMeta("Meta no informó COST. Revisa la línea de crédito y los permisos de la WABA.")
            try:
                ts, volumen = int(p["start"]), Decimal(str(p["volume"]))
                costo = Decimal(str(p["cost"]))
            except (KeyError, ValueError, TypeError, InvalidOperation, OverflowError):
                raise ErrorMeta("Costo, volumen o fecha incompletos") from None
            if (not inicio <= ts < fin or not volumen.is_finite() or not costo.is_finite()
                    or not 0 <= volumen <= 2147483647 or volumen != int(volumen)
                    or not 0 <= costo < 10**16 or (costo and not volumen)
                    or p.get("currency", moneda) != moneda):
                raise ErrorMeta("Importe, moneda o intervalo inválido")
            if ts in intervalos:
                if intervalos[ts] != (volumen, costo):
                    raise ErrorMeta("Intervalos contradictorios de Meta")
                continue
            intervalos[ts] = volumen, costo
            dia = datetime.fromtimestamp(ts, ZONA).date()
            n, suma = totales.get(dia, (0, Decimal(0)))
            totales[dia] = n + int(volumen), suma + costo
    return numero, moneda, totales
