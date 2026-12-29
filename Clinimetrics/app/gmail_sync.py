"""Sincronización de solo lectura. Una ejecución concurrente por base."""
import asyncio
import base64
import logging
import re

import httpx
from .secrets import crypt
from .database import connect
from .meta_receipts import SENDER, parse_receipt

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN = "https://oauth2.googleapis.com/token"


class GmailError(Exception):
    pass


def vault(value, decrypt=False):
    raw = value if decrypt else value.encode()
    try:
        result = crypt(raw, decrypt)
        return result.decode() if decrypt else result
    except Exception:
        raise GmailError("GMAIL_KEY") from None


def google(client, url, *, data=None, token=None, params=None):
    try:
        if data is not None:
            response = client.post(url,data=data)
        else:
            response = client.get(url,headers={"Authorization":"Bearer "+token},params=params)
        if response.status_code == 401 or (response.status_code == 400 and
                                           response.json().get("error") == "invalid_grant"):
            raise GmailError("GMAIL_AUTH")
        if response.status_code == 403:
            raise GmailError("GMAIL_PERMISSION")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError,ValueError):
        raise GmailError("GMAIL_NETWORK") from None


def scan(cur, client, config, bounds=None):
    cid,secret,refresh,page,history = config
    result = google(client,TOKEN,data=dict(client_id=cid,client_secret=vault(secret,True),
                    refresh_token=vault(refresh,True),grant_type="refresh_token"))
    access = result["access_token"]
    query = f'from:{SENDER} subject:"Tu recibo de WhatsApp"'
    if bounds:
        # Incluir la medianoche aunque Gmail interprete after como exclusivo.
        query += f" after:{bounds[0]-1} before:{bounds[1]}"
    elif not history:
        query += " newer_than:30d"
    params = {"q":query,"maxResults":40}
    if page:
        params["pageToken"] = page
    messages = google(client,API+"/messages",token=access,params=params)
    count = skipped = 0
    for item in messages.get("messages",[]):
        mid = item["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",mid):
            continue
        cur.execute("SELECT 1 FROM meta_receipts WHERE message_id=%s",(mid,))
        if cur.fetchone():
            continue
        msg = google(client,API+"/messages/"+mid,token=access,params={"format":"raw"})
        if bounds and not bounds[0]*1000 <= int(msg["internalDate"]) < bounds[1]*1000:
            continue
        receipt = parse_receipt(base64.urlsafe_b64decode(msg["raw"]+"==="),msg["internalDate"])
        if not receipt:
            skipped += 1
            continue
        cur.execute("""INSERT INTO meta_receipts(message_id,waba,received,start_day,end_day,subtotal,vat,total,issue)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id""",
                    (mid,*receipt))
        count += cur.rowcount
    return count, skipped, messages.get("nextPageToken")


def synchronize(cfg, manual=False, history=False, bounds=None, cursor=None):
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("SELECT GET_LOCK(CONCAT('gmail:',LEFT(SHA2(DATABASE(),256),48)),0)")
        if cur.fetchone()[0]!=1:
            if manual:
                raise GmailError("GMAIL_BUSY")
            return
        cur.execute("""SELECT client_id,client_secret,refresh_token,page_token,history_mode,revision,
                       next_sync IS NULL OR next_sync<=UTC_TIMESTAMP() FROM gmail_settings WHERE id=1""")
        cid,secret,refresh,page,previous,revision,due = cur.fetchone()
        if not refresh:
            if manual:
                raise GmailError("GMAIL_AUTH")
            return
        if not manual and not due:
            return
        if bounds:
            page = cursor
        elif history and not previous:
            page = None
        try:
            with httpx.Client(timeout=12,trust_env=False) as client:
                count,skipped,next_page = scan(cur,client,(cid,secret,refresh,page,history or previous),bounds)
            if bounds:
                cur.execute("SELECT revision FROM gmail_settings WHERE id=1 FOR UPDATE")
                if cur.fetchone()[0]!=revision:
                    raise GmailError("GMAIL_CHANGED")
                db.commit()
                return dict(added=count,skipped=skipped,cursor=next_page)
            cur.execute("""UPDATE gmail_settings SET last_sync=UTC_TIMESTAMP(),last_error=%s,revision=revision+1,
                next_sync=DATE_ADD(UTC_TIMESTAMP(), INTERVAL 1 HOUR),page_token=%s,history_mode=%s
                WHERE id=1 AND revision=%s""",
                ("GMAIL_UNVERIFIED" if skipped else None,next_page,bool(next_page and (history or previous)),revision))
            if cur.rowcount!=1:
                raise GmailError("GMAIL_CHANGED")
            db.commit()
            return dict(added=count,skipped=skipped,more=bool(next_page))
        except Exception as exc:
            db.rollback()
            error = str(exc) if isinstance(exc,GmailError) else "GMAIL_READ"
            if bounds:
                raise GmailError(error) from None
            cur.execute("""UPDATE gmail_settings SET last_error=%s,
                next_sync=DATE_ADD(UTC_TIMESTAMP(),INTERVAL 1 HOUR) WHERE id=1 AND revision=%s""",
                (error,revision))
            db.commit()
            raise GmailError(error) from None


async def poll(cfg):
    while True:
        try:
            await asyncio.to_thread(synchronize,cfg)
        except GmailError:
            pass  # El panel lee el último error de la base.
        except Exception as exc:
            logging.getLogger("uvicorn.error").warning("Sincronización Gmail no disponible (%s)",type(exc).__name__)
        await asyncio.sleep(30)
