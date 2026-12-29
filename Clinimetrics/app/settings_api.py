from fastapi import APIRouter, HTTPException, Request

from .auth import identity, ok
from .catalog import global_admin
from .configuration import Options, Preferences, protect, read, public_origin
from .database import connect
from .expenses import Conflict, Forbidden


def administrator(cur, request):
    actor, _ = identity(cur, request)
    cur.execute("SELECT 1 FROM centers WHERE active LIMIT 1")
    if not cur.fetchone() or not global_admin(cur, actor):
        raise Forbidden()
    return actor


def public(values):
    if not values:
        raise HTTPException(503)
    return {**{k: values[k] for k in ("version","public_url","smtp_host","smtp_port","smtp_from","smtp_user",
                                       "reports_enabled")},
            "has_password": bool(values["smtp_password"])}


def routes(cfg):
    router = APIRouter(prefix="/api")

    @router.put("/me/preferences")
    def preferences(request: Request, body: Preferences):
        with connect(cfg) as db, db.cursor() as cur:
            actor, _ = identity(cur, request)
            cur.execute("""INSERT INTO user_preferences(user_id,theme,compact) VALUES(%s,%s,%s)
                ON DUPLICATE KEY UPDATE theme=VALUES(theme),compact=VALUES(compact)""",
                (actor,body.theme,body.compact))
            db.commit()
            return ok(body.model_dump())

    @router.get("/settings")
    def settings(request: Request):
        with connect(cfg) as db, db.cursor() as cur:
            administrator(cur, request)
            return ok(public(read(cur)))

    @router.put("/settings")
    def update(request: Request, body: Options):
        with connect(cfg) as db, db.cursor() as cur:
            actor = administrator(cur, request)
            old = read(cur, lock=True)
            if not old or old["version"] != body.version:
                raise Conflict("STALE_VERSION")
            try:
                origin = public_origin(body.public_url, cfg.env) if body.public_url is not None else old["public_url"]
            except ValueError:
                raise Conflict("INVALID_PUBLIC_URL")
            password = body.smtp_password.get_secret_value()
            changed = any(old[k] != getattr(body,k) for k in ("smtp_host","smtp_port","smtp_user"))
            if changed and old["smtp_password"] and not password and not body.clear_password:
                raise Conflict("SMTP_PASSWORD_REQUIRED")
            secret = None if body.clear_password else protect(password) or old["smtp_password"]
            if body.reports_enabled and not secret:
                raise Conflict("SMTP_PASSWORD_REQUIRED")
            cur.execute("""UPDATE app_settings SET version=version+1,smtp_host=%s,smtp_port=%s,
                smtp_from=%s,smtp_user=%s,smtp_password=%s,reports_enabled=%s,
                public_url=%s,updated_by=%s WHERE id=1""",
                (body.smtp_host,body.smtp_port,body.smtp_from,body.smtp_user,secret,
                 body.reports_enabled,origin,actor))
            result = public(read(cur))
            db.commit()
            if cfg.env != "production":
                cfg.public_url = origin
            return ok(result)

    return router
