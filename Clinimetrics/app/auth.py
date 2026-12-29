import json
import logging
from .journal import record
from datetime import date
import hashlib
import hmac
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from getpass import getpass

from fastapi.concurrency import run_in_threadpool
import asyncio
from starlette.websockets import WebSocketDisconnect
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, Field, field_validator

from .database import Settings, connect
from .expenses import Conflict, Expense, Edit, Forbidden, require, save


def websocket_origin_allowed(cfg, origin, host):
    configured = cfg.public_url.rstrip("/")
    if not origin or origin == "null":
        return False
    if origin == configured:
        return True
    # Solo admitir el otro nombre de loopback en HTTP local, con el mismo puerto.
    if cfg.env not in {"development", "test"}:
        return False
    local = re.fullmatch(r"http://(127[.]0[.]0[.]1|localhost)(:[0-9]{1,5})?", configured)
    if not local:
        return False
    alias = "localhost" if local[1] == "127.0.0.1" else "127.0.0.1"
    expected = alias + (local[2] or "")
    return host == expected and origin == "http://" + expected


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**17,
                         r=8, p=1, maxmem=256*1024*1024)
    return f"scrypt1:{salt}:{key.hex()}"


def matches(password, stored):
    parts = stored.split(":")
    ok = len(parts) == 3 and parts[0] == "scrypt1"
    computed = password_hash(password, parts[1] if ok else None)
    return ok and hmac.compare_digest(computed, stored)


class Address(BaseModel):
    email: str = Field(max_length=254)

    @field_validator("email")
    @classmethod
    def normalize(cls, email):
        if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email.strip()):
            raise ValueError("Correo inválido")
        return email.strip().lower()


class Login(Address):
    password: str = Field(min_length=1, max_length=256)


class Invite(Address):
    centers: set[int] = Field(min_length=1, max_length=100)
    role: str = Field(pattern="^(admin|editor|viewer)$")


class Reset(BaseModel):
    token: str = Field(min_length=32,max_length=120)
    password: str = Field(min_length=12,max_length=256)


class Accept(Reset):
    name: str = Field(min_length=1,max_length=150,pattern=r"\S")


def validate_admin(cfg):
    if not 1 <= len(cfg.admin_name.strip()) <= 150:
        raise ValueError("El nombre del administrador debe tener entre 1 y 150 caracteres.")
    try:
        return Address(email=cfg.admin_email).email
    except ValueError:
        raise ValueError("El correo del administrador no es válido.") from None


def validate_password(password):
    if not 12 <= len(password) <= 256:
        raise ValueError("La contraseña debe tener entre 12 y 256 caracteres.")


def bootstrap(cfg, password):
    email = validate_admin(cfg)
    validate_password(password)
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("SELECT id FROM roles WHERE code='admin' FOR UPDATE")
        role = cur.fetchone()[0]
        cur.execute("SELECT id FROM users LIMIT 1")
        if cur.fetchone():
            raise Conflict("ALREADY_INITIALIZED")
        cur.execute("INSERT INTO users(name,email,password_hash) VALUES (%s,%s,%s)",
                    (cfg.admin_name.strip(),email,password_hash(password)))
        user = cur.lastrowid
        cur.execute("INSERT INTO memberships SELECT %s,id,%s FROM centers", (user,role))
        db.commit()
        return user


def send_link(cfg, email, kind, token):
    from .configuration import runtime
    cfg = runtime(cfg)
    if not cfg.smtp_password.get_secret_value():
        raise HTTPException(503,"MAIL_UNAVAILABLE")
    if cfg.env == "production" and not cfg.public_url.startswith("https://"):
        raise HTTPException(503,"HTTPS_REQUIRED")
    msg = EmailMessage()
    msg["From"], msg["To"] = cfg.smtp_from, email
    invite = kind == "invite"
    msg["Subject"] = "Invitación a CliniMetrics" if invite else "CliniMetrics · Recuperar contraseña"
    from .urls import public_url
    url = public_url(cfg, "/access#") + kind + "=" + token
    deadline = "48 horas" if invite else "30 minutos"
    msg.set_content(f"Abre este enlace de un solo uso en las próximas {deadline}.\n\n{url}")
    try:
        with smtplib.SMTP(cfg.smtp_host,cfg.smtp_port,timeout=10) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(cfg.smtp_user,cfg.smtp_password.get_secret_value())
            smtp.send_message(msg)
    except OSError as exc:
        raise HTTPException(503,"MAIL_UNAVAILABLE") from exc


def identity(cur, request):
    cur.execute("""SELECT s.user_id,s.id FROM sessions s JOIN users u ON s.user_id=u.id
                   WHERE token_hash=%s AND s.revoked_at IS NULL AND s.expires_at>UTC_TIMESTAMP()
                   AND u.active LOCK IN SHARE MODE""",(digest(request.cookies.get("cf_session","")),))
    row = cur.fetchone()
    if not row:
        raise HTTPException(401,"UNAUTHENTICATED")
    expected = request.headers.get("X-CF-User")
    if expected is not None and expected != str(row[0]):
        raise HTTPException(401,"SESSION_CHANGED")
    return row


def revoke(cur, user):
    cur.execute("UPDATE sessions SET revoked_at=UTC_TIMESTAMP() WHERE user_id=%s AND revoked_at IS NULL",(user,))
    cur.execute("DELETE l FROM cell_locks l JOIN sessions s ON l.session_id=s.id WHERE s.user_id=%s",(user,))


def ok(data=True):
    return {"data":data,"error":None}


def routes(cfg):
    router = APIRouter(prefix="/api")

    @router.post("/login")
    def login(payload: Login, response: Response):
        with connect(cfg) as db, db.cursor() as cur:
            cur.execute("SELECT id,password_hash FROM users WHERE email=%s AND active LOCK IN SHARE MODE",
                        (payload.email,))
            row = cur.fetchone()
            if not matches(payload.password,row[1] if row else ""):
                raise HTTPException(401,"INVALID_CREDENTIALS")
            token = secrets.token_urlsafe(32)
            cur.execute("""INSERT INTO sessions(user_id,token_hash,expires_at)
                           VALUES (%s,%s,UTC_TIMESTAMP()+INTERVAL 8 HOUR)""",(row[0],digest(token)))
            db.commit()
        response.set_cookie("cf_session",token,path=cfg.root_path+"/",httponly=True,secure=cfg.env=="production" or
                            cfg.public_url.startswith("https://"),samesite="strict",max_age=28800)
        return ok()

    @router.post("/logout")
    def logout(request: Request,response: Response):
        with connect(cfg) as db, db.cursor() as cur:
            token = digest(request.cookies.get("cf_session",""))
            cur.execute("UPDATE sessions SET revoked_at=UTC_TIMESTAMP() WHERE token_hash=%s",(token,))
            cur.execute("DELETE l FROM cell_locks l JOIN sessions s ON l.session_id=s.id WHERE s.token_hash=%s",(token,))
            db.commit()
        response.delete_cookie("cf_session",path=cfg.root_path+"/",httponly=True,
                               secure=cfg.env=="production" or cfg.public_url.startswith("https://"),samesite="strict")
        return ok()

    @router.get("/me")
    def me(request: Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            cur.execute("SELECT name,email FROM users WHERE id=%s",(actor,))
            name,email = cur.fetchone()
            from .catalog import global_admin
            admin = global_admin(cur, actor)
            cur.execute("SELECT theme,compact FROM user_preferences WHERE user_id=%s",(actor,))
            row = cur.fetchone()
            preferences = dict(theme=row[0],compact=bool(row[1])) if row else None
            cur.execute("""SELECT c.id,c.code,r.code FROM memberships m JOIN centers c ON m.center_id=c.id
                           JOIN roles r ON r.id=m.role_id WHERE m.user_id=%s AND c.active ORDER BY c.sort_order""",(actor,))
            return ok(dict(id=actor,name=name,email=email,preferences=preferences,global_admin=admin,centers=[
                dict(id=i,code=c,role=r) for i,c,r in cur]))

    @router.get("/centers/{center}/team")
    def team(center:int,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("""SELECT u.id,u.name,u.email,r.code,u.active FROM memberships m
                           JOIN users u ON u.id=m.user_id JOIN roles r ON r.id=m.role_id
                           WHERE m.center_id=%s ORDER BY u.name,u.id""",(center,))
            members=[dict(id=i,name=n,email=e,role=r,active=bool(a)) for i,n,e,r,a in cur]
            cur.execute("""SELECT i.id,i.email,r.code,i.expires_at,i.expires_at<=UTC_TIMESTAMP()
                           FROM invitation_centers x JOIN invitations i ON x.invitation_id=i.id
                           JOIN roles r ON r.id=i.role_id WHERE x.center_id=%s
                           AND i.used_at IS NULL AND i.revoked_at IS NULL ORDER BY i.id DESC""",(center,))
            invitations=[dict(id=i,email=e,role=r,expires=t.isoformat()+"Z",expired=bool(expired))
                         for i,e,r,t,expired in cur]
            return ok(dict(members=members,invitations=invitations))

    @router.post("/invitations")
    def invite(payload: Invite,request: Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            for center in sorted(payload.centers):
                require(cur,actor,center,("admin",))
            cur.execute("SELECT id FROM users WHERE email=%s",(payload.email,))
            if cur.fetchone():
                raise Conflict("ACCOUNT_EXISTS")
            token = secrets.token_urlsafe(32)
            cur.execute("""INSERT INTO invitations(email,role_id,invited_by,token_hash,expires_at)
                           SELECT %s,id,%s,%s,UTC_TIMESTAMP()+INTERVAL 48 HOUR FROM roles WHERE code=%s""",
                        (payload.email,actor,digest(token),payload.role))
            key = cur.lastrowid
            cur.executemany("INSERT INTO invitation_centers VALUES (%s,%s)",[(key,c) for c in payload.centers])
            for center in sorted(payload.centers):
                record(cur,actor,center,"invitation",key,"invite",None,{"role":payload.role})
            send_link(cfg,payload.email,"invite",token)
            db.commit()
            return ok({"id":key})

    @router.post("/invitations/{key}/{action}")
    def change_invitation(key:int,action:str,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            cur.execute("""SELECT email FROM invitations WHERE id=%s AND used_at IS NULL
                           AND revoked_at IS NULL FOR UPDATE""",(key,))
            row = cur.fetchone()
            if not row or action not in ("cancel","resend"):
                raise HTTPException(404)
            cur.execute("SELECT center_id FROM invitation_centers WHERE invitation_id=%s",(key,))
            for (center,) in cur.fetchall():
                require(cur,actor,center,("admin",))
                record(cur,actor,center,"invitation",key,action,{"pending":True},{"pending":action=="resend"})
            if action == "cancel":
                cur.execute("UPDATE invitations SET revoked_at=UTC_TIMESTAMP() WHERE id=%s",(key,))
            else:
                token = secrets.token_urlsafe(32)
                cur.execute("""UPDATE invitations SET token_hash=%s,expires_at=UTC_TIMESTAMP()+INTERVAL 48 HOUR,
                               invited_by=%s WHERE id=%s""",(digest(token),actor,key))
                send_link(cfg,row[0],"invite",token)
            db.commit()
            return ok()

    @router.post("/accept")
    def accept(payload: Accept):
        with connect(cfg) as db, db.cursor() as cur:
            cur.execute("""SELECT id,email,role_id,invited_by FROM invitations WHERE token_hash=%s
                           AND used_at IS NULL AND revoked_at IS NULL AND expires_at>UTC_TIMESTAMP() FOR UPDATE""",
                        (digest(payload.token),))
            row = cur.fetchone()
            if not row:
                raise HTTPException(400,"INVALID_LINK")
            key,email,role,admin = row
            cur.execute("SELECT center_id FROM invitation_centers WHERE invitation_id=%s",(key,))
            for (center,) in cur.fetchall():
                require(cur,admin,center,("admin",))
            cur.execute("INSERT INTO users(name,email,password_hash) VALUES (%s,%s,%s)",
                        (payload.name.strip(),email,password_hash(payload.password)))
            user = cur.lastrowid
            cur.execute("""INSERT INTO memberships SELECT %s,center_id,%s FROM invitation_centers
                           WHERE invitation_id=%s""",(user,role,key))
            cur.execute("SELECT center_id FROM invitation_centers WHERE invitation_id=%s ORDER BY center_id",(key,))
            for (center,) in cur.fetchall():
                record(cur,user,center,"membership",user,"accept",None,{"role_id":role,"invitation":key})
            cur.execute("UPDATE invitations SET used_at=UTC_TIMESTAMP() WHERE id=%s",(key,))
            db.commit()
        return ok()

    @router.post("/forgot")
    def forgot(payload:Address):
        with connect(cfg) as db, db.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE email=%s AND active FOR UPDATE",(payload.email,))
            row = cur.fetchone()
            if row:
                token = secrets.token_urlsafe(32)
                cur.execute("UPDATE password_resets SET revoked_at=UTC_TIMESTAMP() WHERE user_id=%s",(row[0],))
                cur.execute("""INSERT INTO password_resets(user_id,token_hash,expires_at)
                               VALUES (%s,%s,UTC_TIMESTAMP()+INTERVAL 30 MINUTE)""",(row[0],digest(token)))
                try:
                    send_link(cfg,payload.email,"reset",token)
                except HTTPException:
                    return ok()
                db.commit()
        return ok()

    @router.post("/reset")
    def reset(payload:Reset):
        with connect(cfg) as db, db.cursor() as cur:
            cur.execute("""SELECT user_id FROM password_resets WHERE token_hash=%s AND revoked_at IS NULL
                           AND expires_at>UTC_TIMESTAMP() FOR UPDATE""",(digest(payload.token),))
            row = cur.fetchone()
            if not row:
                raise HTTPException(400,"INVALID_LINK")
            user = row[0]
            cur.execute("UPDATE users SET password_hash=%s WHERE id=%s",(password_hash(payload.password),user))
            cur.execute("UPDATE password_resets SET revoked_at=UTC_TIMESTAMP() WHERE user_id=%s",(user,))
            revoke(cur,user)
            db.commit()
        return ok()

    @router.delete("/centers/{center}/members/{user}")
    def remove(center:int,user:int,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            require(cur,actor,center,("admin",))
            if user == actor:
                raise Forbidden()
            cur.execute("SELECT role_id FROM memberships WHERE center_id=%s AND user_id=%s FOR UPDATE",(center,user))
            prior = cur.fetchone()
            if not prior:
                raise HTTPException(404)
            record(cur,actor,center,"membership",user,"revoke",{"role_id":prior[0]},None)
            cur.execute("DELETE FROM memberships WHERE center_id=%s AND user_id=%s",(center,user))
            if not cur.rowcount:
                raise HTTPException(404)
            cur.execute("""DELETE l FROM cell_locks l JOIN sessions s ON s.id=l.session_id
                           JOIN movements m ON m.id=l.movement_id WHERE s.user_id=%s AND m.center_id=%s""",(user,center))
            db.commit()
        return ok()

    @router.post("/movements")
    def create_movement(payload:Expense,request:Request):
        return ok(save(cfg,lambda cur:identity(cur,request),payload))

    @router.patch("/movements/{key}")
    def edit_movement(key:int,payload:Edit,request:Request):
        return ok(save(cfg,lambda cur:identity(cur,request),payload,key))

    @router.get("/centers/{center}/movements")
    def movements(center:int,request:Request,export:bool=False,day:date|None=None,include_void:bool=False,
                  start:date|None=None,end:date|None=None):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            require(cur,actor,center)
            cur.execute("""SELECT m.id,m.effective_date,m.cut_amount,m.payable,m.version,m.category_id,
                           m.channel_id,m.description,j.after_json,m.status,m.origin,m.external_ref,
                           m.created_by,u.name,m.created_at,c.code,m.updated_by,v.name,m.updated_at
                           FROM movements m JOIN centers c ON c.id=m.center_id
                           JOIN users u ON m.created_by=u.id JOIN users v ON m.updated_by=v.id JOIN changes j
                           ON j.entity='movement' AND j.entity_id=m.id AND j.field_name='create'
                           WHERE m.center_id=%s AND (m.status='active' OR (%s AND m.status='void'))
                           AND (%s IS NULL OR m.effective_date=%s) AND (%s IS NULL OR m.effective_date>=%s)
                           AND (%s IS NULL OR m.effective_date<=%s) ORDER BY m.effective_date,m.id""",
                        (center,include_void,day,day,start,start,end,end))
            rows = [dict(id=i,date=d.isoformat(),cut_amount=str(c),payable=str(p),version=v,
                         category_id=k,channel_id=h,description=desc,labels=[code if pos==2 else label for pos,label in enumerate(json.loads(snapshot)["labels"])],
                         status=status,origin=origin,reference=reference,author_id=creator,
                         author=name,created=created.isoformat()+"Z",updated_by=editor,
                         editor=editor_name,updated=updated.isoformat()+"Z")
                    for i,d,c,p,v,k,h,desc,snapshot,status,origin,reference,creator,name,created,code,editor,editor_name,updated in cur]
        if export:
            lines = ["id,date,cut_amount,payable,version"]
            lines.extend(",".join((str(r[k]) for k in ("id","date","cut_amount","payable","version"))) for r in rows)
            return Response("\r\n".join(lines),media_type="text/csv")
        return ok(rows)

    connections = {}

    def events(ws,center,last,peers):
        with connect(cfg) as db, db.cursor() as cur:
            actor,session = identity(cur,ws)
            admin = require(cur,actor,center)=="admin"
            cur.execute("""SELECT id,period_start,seq,entity_id,version,entity FROM changes
                           WHERE center_id=%s AND id>%s AND (%s OR entity NOT IN ('invitation','membership'))
                           ORDER BY id LIMIT 100""",(center,last,admin))
            batch = [dict(id=i,period=p.isoformat(),seq=s,entity_id=m,version=v,entity=kind) for i,p,s,m,v,kind in cur]
            peers.add(session)
            ids = ",".join(["%s"]*len(peers))
            cur.execute(f"""SELECT DISTINCT u.id,u.name FROM sessions s JOIN users u ON u.id=s.user_id
                            JOIN memberships m ON m.user_id=u.id WHERE m.center_id=%s AND u.active
                            AND s.revoked_at IS NULL AND s.expires_at>UTC_TIMESTAMP()
                            AND s.id IN ({ids}) ORDER BY u.id""",(center,*peers))
            presence=[dict(id=i,name=n) for i,n in cur]
            cur.execute("""SELECT l.movement_id,l.field_name,u.name,l.lease FROM cell_locks l
                           JOIN movements m ON m.id=l.movement_id JOIN sessions s ON s.id=l.session_id
                           JOIN users u ON u.id=s.user_id WHERE m.center_id=%s AND l.expires_at>UTC_TIMESTAMP(6)
                           AND s.revoked_at IS NULL AND s.expires_at>UTC_TIMESTAMP() AND u.active""",(center,))
            return batch,session,presence,[dict(id=i,field=f,name=n) for i,f,n,_ in cur]

    @router.websocket("/centers/{center}/events")
    async def subscribe(ws:WebSocket,center:int,after:int=0):
        if not websocket_origin_allowed(cfg, ws.headers.get("origin"), ws.headers.get("host")):
            logging.getLogger("uvicorn.error").warning(
                "WebSocket rechazado por origen. Revisa la URL base en Configuración y el dominio del navegador.")
            await ws.close(code=1008)
            return
        await ws.accept()
        last = max(0,after)
        try:
            while True:
                peers = {s for c,s in connections.values() if c==center}
                batch,session,presence,locks = await run_in_threadpool(events,ws,center,last,peers)
                connections[ws] = (center,session)
                if batch:
                    last = batch[-1]["id"]
                await ws.send_json({"events":batch,"presence":presence,"locks":locks})
                try:
                    message = await asyncio.wait_for(ws.receive(),timeout=1)
                    if message["type"]=="websocket.disconnect":
                        return
                    await asyncio.sleep(1)
                except asyncio.TimeoutError:
                    pass
        except WebSocketDisconnect:
            return
        except (Forbidden,HTTPException):
            await ws.close(code=1008)
        finally:
            connections.pop(ws,None)

    return router


def initialize(cfg):
    try:
        validate_admin(cfg)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print(f"Administrador inicial: {cfg.admin_name.strip()}")
    while True:
        password = getpass("Contraseña inicial (12 a 256 caracteres, entrada oculta): ")
        try:
            validate_password(password)
        except ValueError as exc:
            print(exc)
            continue
        if password != getpass("Repite la contraseña: "):
            print("Las contraseñas no coinciden. Inténtalo nuevamente.")
            continue
        try:
            bootstrap(cfg, password)
        except Conflict:
            raise SystemExit("Ya hay usuarios registrados. Inicia sin -Initialize.") from None
        print("Administrador creado.")
        return


if __name__ == "__main__":
    initialize(Settings.from_env())
