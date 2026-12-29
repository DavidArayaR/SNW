"""Prueba de acceso y sincronización de costos diarios de WhatsApp Business."""
import asyncio
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .auth import ok
from .database import connect
from .expenses import Conflict
from .gmail import received_bounds
from .gmail_sync import GmailError, vault
from .settings_api import administrator
from .meta_movements import apply_results


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    api_version: str = Field(pattern=r"^v[1-9][0-9]{0,2}\.[0-9]{1,2}$")
    token: SecretStr = Field(default=SecretStr(""),max_length=4096)
    clear_token: bool = False
    enabled: bool


class Query(BaseModel):
    start: date
    end: date


def accounts(cur):
    cur.execute("""SELECT a.waba,c.code,a.system_code FROM meta_accounts a
                   JOIN centers c ON c.id=a.center_id WHERE c.active ORDER BY c.sort_order,a.system_code""")
    return [dict(waba=w,clinic=c,system=s) for w,c,s in cur]


def status(cur):
    cur.execute("""SELECT version,api_version,access_token IS NOT NULL,enabled,last_sync,next_sync,last_result
                   FROM meta_api_settings WHERE id=1""")
    version,api,token,enabled,last,due,result = cur.fetchone()
    return dict(version=version,api_version=api,has_token=bool(token),enabled=bool(enabled),
                last=last.isoformat()+"Z" if last else None,next=due.isoformat()+"Z" if due else None,
                result=json.loads(result) if result else None,accounts=accounts(cur))


class MetaError(Exception):
    pass


def graph(client, path, params):
    response = client.get(path,params=params)
    if response.status_code==429:
        raise MetaError("LIMIT")
    if response.status_code>=500:
        raise MetaError("NETWORK")
    body = response.json(parse_float=Decimal)
    if response.status_code!=200 or "error" in body:
        code = body.get("error",{}).get("code")
        if code==190 or response.status_code==401:
            raise MetaError("TOKEN")
        if code in (4,17,613):
            raise MetaError("LIMIT")
        if code==100:
            raise MetaError("ACCOUNT")
        raise MetaError("PERMISSION")
    return body


def read_account(client, account, start, end, *, daily=False):
    try:
        waba = account["waba"]
        if not re.fullmatch(r"[0-9]{5,32}",waba):
            raise MetaError("ACCOUNT")
        profile = graph(client,waba,{"fields":"id,currency"})
        currency = profile.get("currency","")
        if str(profile["id"])!=waba or not re.fullmatch("[A-Z]{3}",currency):
            raise MetaError("CURRENCY")
        params = dict(start=start,end=end,granularity="HALF_HOUR" if daily else "DAILY",
                      metric_types='["COST","VOLUME"]')
        days = {}
        total = Decimal(0)
        volume = points = 0
        for _ in range(20):
            page = graph(client,waba+"/pricing_analytics",params)
            for group in page["data"]:
                for point in group.get("data_points",[group]):
                    cost = Decimal(str(point["cost"]))
                    messages = int(point["volume"])
                    if not cost.is_finite() or not 0<=cost<=10**20 or messages<0:
                        raise MetaError("FORMAT")
                    if daily:
                        timestamp=int(point["start"])
                        if not start<=timestamp<end:
                            continue
                        day=datetime.fromtimestamp(timestamp,ZoneInfo("America/Santiago")).date().isoformat()
                        value=days.setdefault(day,dict(cost=Decimal(0),volume=0))
                        value["cost"]+=cost
                        value["volume"]+=messages
                    total += cost
                    volume += messages
                    points += 1
            paging = page.get("paging",{})
            if not paging.get("next"):
                break
            # Nunca seguir URLs de paginación que puedan incluir credenciales.
            cursor = paging.get("cursors",{}).get("after")
            if not cursor or cursor==params.get("after"):
                raise MetaError("FORMAT")
            params["after"] = cursor
        else:
            raise MetaError("LIMIT")
        result=dict(**account,currency=currency,cost=str(total) if points else None,volume=volume)
        if daily:
            for value in days.values():
                value["cost"]=str(value["cost"])
            result["days"]=days
        return result
    except MetaError as exc:
        error = str(exc)
    except httpx.HTTPError:
        error = "NETWORK"
    except (KeyError,ValueError,TypeError,AttributeError,InvalidOperation,OverflowError):
        error = "FORMAT"
    return dict(**account,error=error)


def consult(cfg, query=None, *, sync_actor=None):
    automatic = query is None
    write = automatic or sync_actor is not None
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("SELECT GET_LOCK(CONCAT('meta:',LEFT(SHA2(DATABASE(),256),48)),0)")
        if cur.fetchone()[0]!=1:
            raise Conflict("META_BUSY")
        cur.execute("""SELECT version,api_version,access_token,enabled,
                       next_sync IS NULL OR next_sync<=UTC_TIMESTAMP(),updated_by FROM meta_api_settings WHERE id=1""")
        revision,api,secret,enabled,due,owner = cur.fetchone()
        if automatic and not (enabled and due):
            return
        if not secret:
            raise Conflict("META_TOKEN")
        if automatic:
            today = datetime.now(ZoneInfo("America/Santiago")).date()
            query = Query(start=today-timedelta(days=1),end=today)
        start,end = received_bounds(query.start,query.end)
        if (query.end-query.start).days>=31:
            raise Conflict("META_RANGE")
        selected = accounts(cur)
        if not selected and not automatic:
            raise Conflict("META_ACCOUNTS")
        db.commit()
        try:
            token = vault(secret,True)
            with httpx.Client(base_url=f"https://graph.facebook.com/{api}/",timeout=10,
                              trust_env=False,follow_redirects=False,
                              headers={"Authorization":"Bearer "+token}) as client:
                with ThreadPoolExecutor(max_workers=6) as pool:
                    rows = list(pool.map(lambda a:read_account(client,a,start,end,daily=write),selected))
        except GmailError:
            if not automatic:
                raise Conflict("META_KEY") from None
            rows = [dict(**a,error="KEY") for a in selected]
        result = dict(start=query.start.isoformat(),end=query.end.isoformat(),rows=rows)
        if write:
            cur.execute("SELECT version FROM meta_api_settings WHERE id=1 FOR UPDATE")
            if cur.fetchone()[0]!=revision:
                raise Conflict("STALE_VERSION")
            apply_results(cur,owner if automatic else sync_actor,rows)
        if automatic:
            cur.execute("""UPDATE meta_api_settings SET last_result=%s,last_sync=UTC_TIMESTAMP(),
                next_sync=DATE_ADD(UTC_TIMESTAMP(),INTERVAL 1 HOUR) WHERE id=1 AND version=%s AND enabled""",
                (json.dumps(result),revision))
        if write:
            db.commit()
        return result


async def poll_meta(cfg):
    while True:
        try:
            await asyncio.to_thread(consult,cfg)
        except Conflict:
            pass
        except Exception as exc:
            logging.getLogger("uvicorn.error").warning("Consulta Meta no disponible (%s)",type(exc).__name__)
        await asyncio.sleep(60)


def routes(cfg):
    router = APIRouter(prefix="/api/meta")

    @router.get("")
    def read(request: Request):
        with connect(cfg) as db,db.cursor() as cur:
            administrator(cur,request)
            return ok(status(cur))

    @router.put("")
    def save(request: Request, body: Options):
        with connect(cfg) as db,db.cursor() as cur:
            actor = administrator(cur,request)
            cur.execute("SELECT version,access_token FROM meta_api_settings WHERE id=1 FOR UPDATE")
            version,secret = cur.fetchone()
            if version!=body.version:
                raise Conflict("STALE_VERSION")
            token = body.token.get_secret_value().strip()
            if token:
                if body.clear_token or not token.isascii() or not token.isprintable() or " " in token:
                    raise Conflict("META_TOKEN")
                try:
                    secret = vault(token)
                except GmailError:
                    raise Conflict("META_KEY") from None
            if body.clear_token:
                secret = None
            if body.enabled and not secret:
                raise Conflict("META_TOKEN")
            if body.enabled and not accounts(cur):
                raise Conflict("META_ACCOUNTS")
            cur.execute("""UPDATE meta_api_settings SET version=version+1,api_version=%s,access_token=%s,
                           enabled=%s,updated_by=%s,last_sync=NULL,next_sync=NULL,last_result=NULL WHERE id=1""",
                        (body.api_version,secret,body.enabled,actor))
            response = status(cur)
            db.commit()
            return ok(response)

    @router.post("/test")
    def test(request: Request, body: Query):
        with connect(cfg) as db,db.cursor() as cur:
            administrator(cur,request)
        return ok(consult(cfg,body))

    @router.post("/sync")
    def sync(request: Request, body: Query):
        with connect(cfg) as db,db.cursor() as cur:
            actor=administrator(cur,request)
        return ok(consult(cfg,body,sync_actor=actor))

    return router
