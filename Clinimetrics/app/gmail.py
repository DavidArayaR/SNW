import base64
import hashlib
import secrets
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Request, HTTPException
from .urls import page, public_url
from pydantic import BaseModel, Field, SecretStr

from .auth import digest, identity, ok
from .configuration import public_origin
from .database import connect
from .expenses import Conflict
from .gmail_sync import API, SCOPE, TOKEN, GmailError, google, synchronize, vault
from .settings_api import administrator


class Client(BaseModel):
    client_id: str = Field(pattern=r"^[\w.-]+\.apps\.googleusercontent\.com$",max_length=255)
    client_secret: SecretStr = Field(min_length=8,max_length=512)


class Callback(BaseModel):
    code: SecretStr = Field(min_length=1,max_length=4096)
    state: str = Field(min_length=32,max_length=128)


class Account(BaseModel):
    waba: str = Field(pattern=r"^[0-9]{5,32}$")
    center: int = Field(gt=0)
    system: str = Field(pattern="^(SNW|CRM)$")


class ReceiptSearch(BaseModel):
    start: date
    end: date | None = None
    cursor: str | None = Field(default=None,max_length=2048)


def received_bounds(start, end):
    if start is None and end is None:
        return None
    end = end or start
    if not start or start > end or start.year < 1971 or end == date.max:
        raise HTTPException(422)
    zone = ZoneInfo("America/Santiago")
    return tuple(int(datetime.combine(day,time.min,zone).timestamp())
                 for day in (start,end+timedelta(days=1)))


def routes(cfg):
    router = APIRouter(prefix="/api/gmail")

    @contextmanager
    def admin(request):
        try:
            with connect(cfg) as db, db.cursor() as cur:
                actor = administrator(cur,request)
                yield cur,actor
                db.commit()
        except GmailError as exc:
            raise Conflict(str(exc)) from None

    @router.get("/alerts")
    def alerts(request: Request):
        with admin(request) as (cur,_):
            cur.execute("SELECT COUNT(*) FROM meta_receipts WHERE reviewed_at IS NULL")
            return ok(dict(pending=cur.fetchone()[0]))

    @router.get("")
    def status(request: Request, offset: int=0, start: date|None=None, end: date|None=None):
        with admin(request) as (cur,_):
            bounds = received_bounds(start,end)
            lower,upper = (tuple(datetime.fromtimestamp(t,timezone.utc).replace(tzinfo=None)
                                 for t in bounds) if bounds else (None,None))
            cur.execute("""SELECT client_id IS NOT NULL,mailbox,last_sync,last_error,page_token IS NOT NULL
                           FROM gmail_settings WHERE id=1""")
            configured,mailbox,last,error,more = cur.fetchone()
            cur.execute("SELECT waba,center_id,system_code FROM meta_accounts ORDER BY center_id,system_code")
            accounts = [dict(waba=w,center=c,system=s) for w,c,s in cur]
            cur.execute("""SELECT COUNT(*) FROM meta_receipts WHERE reviewed_at IS NULL
                           AND (%s IS NULL OR (received>=%s AND received<%s))""",(lower,lower,upper))
            pending = cur.fetchone()[0]
            cur.execute("""SELECT r.id,r.waba,r.received,r.start_day,r.end_day,r.subtotal,r.vat,r.total,
                r.issue,r.reviewed_at,a.system_code,c.code,
                (SELECT SUM(m.cut_amount+m.payable) FROM movements m
                 JOIN categories k ON k.id=m.category_id JOIN channels h ON h.id=m.channel_id
                 WHERE m.center_id=a.center_id AND m.status='active' AND h.whatsapp_api
                 AND m.effective_date BETWEEN r.start_day AND r.end_day
                 AND ((a.system_code='SNW' AND (m.origin='snw' OR (m.origin='meta' AND k.snw_only)))
                      OR (a.system_code='CRM' AND k.code='crm')))
                FROM meta_receipts r LEFT JOIN meta_accounts a ON a.waba=r.waba
                LEFT JOIN centers c ON c.id=a.center_id
                WHERE (%s IS NULL OR (r.received>=%s AND r.received<%s))
                ORDER BY r.received DESC,r.id DESC LIMIT 51 OFFSET %s""",(lower,lower,upper,max(0,offset)))
            receipts = [dict(id=i,waba=w,received=d.isoformat()+"Z",start=b,end=e,subtotal=sub,vat=v,
                             total=t,issue=err,reviewed=bool(done),system=s,clinic=c,
                             registered=str(int(reg)) if reg is not None else None)
                        for i,w,d,b,e,sub,v,t,err,done,s,c,reg in cur]
            return ok(dict(configured=bool(configured),mailbox=mailbox,error=error,
                           last=last.isoformat()+"Z" if last else None,more=bool(more),
                           accounts=accounts,receipts=receipts[:50],next=len(receipts)>50,pending=pending))

    @router.post("/accounts")
    def add_account(request: Request, body: Account):
        with admin(request) as (cur,_):
            cur.execute("""INSERT INTO meta_accounts(waba,center_id,system_code)
                SELECT %s,id,%s FROM centers WHERE active AND id=%s""",(body.waba,body.system,body.center))
            if not cur.rowcount:
                raise Conflict("INVALID_CENTER")
            return ok()

    @router.delete("/accounts/{waba}")
    def remove_account(request: Request, waba:str):
        with admin(request) as (cur,_):
            cur.execute("DELETE FROM meta_accounts WHERE waba=%s",(waba,))
            return ok()

    @router.post("/review/{receipt}")
    def review(request: Request, receipt:int):
        with admin(request) as (cur,actor):
            cur.execute("""UPDATE meta_receipts SET reviewed_by=%s,reviewed_at=UTC_TIMESTAMP()
                WHERE id=%s AND reviewed_at IS NULL AND issue IS NULL
                AND waba IN (SELECT waba FROM meta_accounts)""",(actor,receipt))
            if not cur.rowcount:
                raise Conflict("STALE_VERSION")
            return ok()

    @router.put("/client")
    def save_client(request: Request, body: Client):
        with admin(request) as (cur,_):
            cur.execute("""UPDATE gmail_settings SET client_id=%s,client_secret=%s,state_hash=NULL,
                verifier=NULL,revision=revision+1 WHERE id=1 AND refresh_token IS NULL""",
                (body.client_id,vault(body.client_secret.get_secret_value())))
            if not cur.rowcount:
                raise Conflict("GMAIL_CONNECTED")
            return ok()

    @router.post("/start")
    def start(request: Request):
        with admin(request) as (cur,_):
            _,session = identity(cur,request)
            cur.execute("SELECT client_id FROM gmail_settings WHERE id=1")
            cid = cur.fetchone()[0]
            origin = public_origin(cfg.public_url,cfg.env)
            if not cid or request.headers.get("origin")!=origin or (
                not origin.startswith("https://") and request.url.hostname not in ("localhost","127.0.0.1")):
                raise Conflict("GMAIL_ORIGIN")
            uri = public_url(cfg,"/api/gmail/callback")
            state = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            cur.execute("""UPDATE gmail_settings SET state_hash=%s,session_id=%s,verifier=%s,
                expires=DATE_ADD(UTC_TIMESTAMP(),INTERVAL 10 MINUTE),redirect_uri=%s WHERE id=1""",
                (digest(state),session,vault(verifier),uri))
            return ok("https://accounts.google.com/o/oauth2/v2/auth?"+urlencode(dict(
                response_type="code",client_id=cid,redirect_uri=uri,scope=SCOPE,access_type="offline",
                prompt="consent",state=state,code_challenge=challenge,code_challenge_method="S256")))

    @router.get("/callback")
    def callback():
        # La cookie de sesión Strict se envía en el POST desde esta página del mismo origen.
        return page(cfg,"gmail_callback.html")

    @router.post("/callback")
    def finish(request: Request, body: Callback):
        with admin(request) as (cur,_):
            _,session = identity(cur,request)
            cur.execute("""SELECT client_id,client_secret,verifier,redirect_uri,revision
                FROM gmail_settings WHERE id=1 AND session_id=%s AND state_hash=%s
                AND expires>UTC_TIMESTAMP() FOR UPDATE""",(session,digest(body.state)))
            row = cur.fetchone()
            if (not row or request.headers.get("origin") != public_origin(cfg.public_url,cfg.env)
                    or public_url(cfg,"/api/gmail/callback") != row[3]):
                raise Conflict("GMAIL_STATE")
            cid,secret,verifier,uri,revision = row
            cur.execute("UPDATE gmail_settings SET state_hash=NULL,verifier=NULL,revision=revision+1 WHERE id=1")
        with admin(request) as (cur,_), httpx.Client(timeout=12,trust_env=False) as client:
            result = google(client,TOKEN,data=dict(client_id=cid,client_secret=vault(secret,True),
                code=body.code.get_secret_value(),redirect_uri=uri,grant_type="authorization_code",
                code_verifier=vault(verifier,True)))
            if not result.get("refresh_token") or SCOPE not in result.get("scope","").split():
                raise GmailError("GMAIL_PERMISSION")
            mailbox = google(client,API+"/profile",token=result["access_token"])["emailAddress"]
            cur.execute("""UPDATE gmail_settings SET mailbox=%s,refresh_token=%s,revision=revision+1,
                last_sync=NULL,next_sync=NULL,last_error=NULL,page_token=NULL,history_mode=0
                WHERE id=1 AND revision=%s""",(mailbox,vault(result["refresh_token"]),revision+1))
            if not cur.rowcount:
                raise Conflict("GMAIL_CHANGED")
            return ok()

    @router.delete("")
    def disconnect(request: Request):
        with admin(request) as (cur,_):
            cur.execute("""UPDATE gmail_settings SET mailbox=NULL,refresh_token=NULL,state_hash=NULL,
                verifier=NULL,client_id=NULL,client_secret=NULL,page_token=NULL,last_error=NULL,
                history_mode=0,revision=revision+1 WHERE id=1""")
            return ok()

    @router.post("/search")
    def search(request: Request, body: ReceiptSearch):
        with admin(request):
            pass
        try:
            return ok(synchronize(cfg,manual=True,bounds=received_bounds(body.start,body.end),cursor=body.cursor))
        except GmailError as exc:
            raise Conflict(str(exc)) from None

    @router.post("/sync")
    def sync(request: Request, history:bool=False):
        with admin(request):
            pass
        try:
            return ok(synchronize(cfg,manual=True,history=history))
        except GmailError as exc:
            raise Conflict(str(exc)) from None

    return router
