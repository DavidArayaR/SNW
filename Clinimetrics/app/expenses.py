import hashlib
import json
from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .database import connect
from .journal import order_commit


class Conflict(Exception):
    pass


class Forbidden(Exception):
    pass


class Expense(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    center_id: int = Field(gt=0)
    effective_date: date
    category_id: int = Field(gt=0)
    channel_id: int = Field(gt=0)
    subcategory_id: int | None = Field(default=None,gt=0)
    cut_amount: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    payable: str = Field(pattern=r"^(0|[1-9][0-9]{0,18})$")
    description: str = Field(max_length=2000)
    external_ref: str | None = Field(default=None, min_length=1, max_length=180)


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    center_id: int = Field(gt=0)
    version: int = Field(gt=0)
    field: str = Field(pattern="^(description|cut_amount|payable|status)$")
    value: str = Field(max_length=2000)
    lease: UUID | None = None
    reason: str | None = Field(default=None,max_length=500)


def require(cur, actor, center, roles=("admin", "editor", "viewer")):
    cur.execute("""SELECT r.code FROM memberships m JOIN roles r ON r.id=m.role_id
                   JOIN users u ON u.id=m.user_id JOIN centers c ON c.id=m.center_id
                   WHERE m.user_id=%s AND m.center_id=%s AND u.active AND c.active
                   LOCK IN SHARE MODE""", (actor, center))
    row = cur.fetchone()
    if not row or row[0] not in roles:
        raise Forbidden()
    return row[0]


def save(cfg, actor, request, movement_id=None):
    with connect(cfg) as db, db.cursor() as cur:
        user = actor(cur) if callable(actor) else actor
        uid,session = user if isinstance(user,tuple) else (user,None)
        result = save_one(cur, uid, session, request, movement_id)
        db.commit()
        return result


def save_one(cur, actor, session, request, movement_id, *, origin="manual"):
    center = request.center_id
    op = str(request.operation_id)
    digest = hashlib.sha256(f"{movement_id}:{request.model_dump_json()}".encode()).digest()
    role = require(cur, actor, center, ("admin", "editor"))
    cur.execute("""INSERT INTO operations(operation_id,user_id,center_id,request_hash)
                   VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE operation_id=operation_id""",
                (op, actor, center, digest))
    cur.execute("SELECT user_id,request_hash,result_json FROM operations WHERE operation_id=%s FOR UPDATE", (op,))
    owner, saved_hash, result = cur.fetchone()
    if owner != actor or digest != saved_hash:
        raise Conflict("OPERATION_REUSED")
    if result:
        return json.loads(result)
    if movement_id is None:
        period = request.effective_date.replace(day=1)
        cur.execute("""INSERT INTO periods(center_id,period_start) VALUES (%s,%s)
                       ON DUPLICATE KEY UPDATE center_id=center_id""", (center, period))
    else:
        cur.execute("SELECT period_start FROM movements WHERE id=%s AND center_id=%s", (movement_id, center))
        row = cur.fetchone()
        if not row:
            raise Forbidden()
        period = row[0]
    cur.execute("SELECT closed_at FROM periods WHERE center_id=%s AND period_start=%s FOR UPDATE", (center, period))
    if cur.fetchone()[0] is not None:
        raise Conflict("PERIOD_CLOSED")
    if movement_id is None:
        cur.execute("""SELECT k.name,h.name,c.code FROM catalog a JOIN categories k ON a.category_id=k.id
                       JOIN channels h ON a.channel_id=h.id JOIN centers c ON a.center_id=c.id
                       WHERE a.center_id=%s AND a.category_id=%s AND a.channel_id=%s
                       AND a.active AND k.active AND h.active AND NOT k.snw_only LOCK IN SHARE MODE""",
                    (center, request.category_id, request.channel_id))
        labels = cur.fetchone()
        if not labels:
            raise Conflict("INVALID_CATALOG")
        if request.subcategory_id:
            cur.execute("SELECT name FROM subcategories WHERE category_id=%s AND id=%s AND active LOCK IN SHARE MODE",
                        (request.category_id,request.subcategory_id))
            sub = cur.fetchone()
            if not sub:
                raise Conflict("INVALID_SUBCATEGORY")
            labels += sub
        total = int(request.cut_amount) + int(request.payable)
        cur.execute("""INSERT INTO movements(center_id,period_start,effective_date,category_id,channel_id,subcategory_id,
                       cut_amount,payable,confirmed,origin,external_ref,description,created_by,updated_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (center, period, request.effective_date, request.category_id, request.channel_id,request.subcategory_id,
                     request.cut_amount, request.payable, total, origin, request.external_ref, request.description, actor, actor))
        movement_id = cur.lastrowid
        field, version, before = "create", 1, None
        after = dict(request.model_dump(mode="json"), labels=labels)
        if origin=="import":
            after["origin"]=origin
    else:
        field = request.field
        cur.execute("""SELECT description,cut_amount,payable,version,status FROM movements
                       WHERE id=%s AND center_id=%s AND origin IN ('manual','import') FOR UPDATE""",
                    (movement_id, center))
        row = cur.fetchone()
        if not row or request.version>row[3]:
            raise Conflict("STALE_VERSION")
        cur.execute("""SELECT field_name,session_id,lease FROM cell_locks WHERE movement_id=%s
                       AND expires_at>UTC_TIMESTAMP(6) AND (field_name=%s OR %s='status') FOR UPDATE""",
                    (movement_id,field,field))
        for locked,owner,lease in cur.fetchall():
            if session!=owner or not request.lease or lease!=str(request.lease):
                raise Conflict("CELL_LOCKED")
        if row[3]!=request.version:
            if field=="status" or (request.reason in ("undo","redo") and not hasattr(request,"movement_id")):
                raise Conflict("STALE_VERSION")
            cur.execute("""SELECT id FROM changes WHERE entity='movement' AND entity_id=%s
                           AND version>%s AND field_name IN (%s,'status','move') LIMIT 1 FOR UPDATE""",
                        (movement_id,request.version,field))
            if cur.fetchone():
                raise Conflict("STALE_VERSION")
        version = row[3] + 1
        if request.lease:
            cur.execute("""DELETE FROM cell_locks WHERE movement_id=%s AND field_name=%s
                           AND session_id=%s AND lease=%s""",(movement_id,field,session,str(request.lease)))
        after = request.value
        if field=="status":
            before = row[4]
            if not (request.reason or "").strip():
                raise Conflict("REASON_REQUIRED")
            if after=="active" and role!="admin":
                raise Forbidden()
            if (before,after) not in (("active","void"),("void","active")):
                raise Conflict("INVALID_STATUS")
            cur.execute("""UPDATE movements SET status=%s,version=%s,updated_by=%s
                           WHERE id=%s AND version=%s""",(after,version,actor,movement_id,row[3]))
        else:
            if row[4]!="active":
                raise Conflict("INVALID_STATUS")
            values = dict(zip(("description","cut_amount","payable"), row))
            before = str(values[field])
            if field!="description" and not (after.isascii() and after.isdecimal() and len(after)<=19
                                              and str(int(after))==after):
                raise Conflict("INVALID_AMOUNT")
            values[field] = after
            cur.execute("""UPDATE movements SET description=%s,cut_amount=%s,payable=%s,confirmed=%s,
                           version=%s,updated_by=%s WHERE id=%s AND version=%s""",
                        (values["description"],values["cut_amount"],values["payable"],
                         int(values["cut_amount"])+int(values["payable"]),version,actor,movement_id,row[3]))
        if cur.rowcount != 1:
            raise Conflict("STALE_VERSION")
    order_commit(cur,center)
    previous = None
    if version>1:
        cur.execute("""SELECT id FROM changes WHERE entity='movement' AND entity_id=%s
                       AND field_name IN ('create',%s) ORDER BY id DESC LIMIT 1 FOR UPDATE""",(movement_id,field))
        previous = cur.fetchone()[0]
    cur.execute("""INSERT INTO sync_points(center_id,period_start,last_seq) VALUES (%s,%s,1)
                   ON DUPLICATE KEY UPDATE last_seq=last_seq+1""", (center, period))
    cur.execute("SELECT last_seq FROM sync_points WHERE center_id=%s AND period_start=%s", (center,period))
    seq = cur.fetchone()[0]
    cur.execute("""INSERT INTO changes(operation_id,center_id,period_start,seq,entity,entity_id,
                   field_name,before_json,after_json,version,reverses_id,reason,source) VALUES (%s,%s,%s,%s,'movement',%s,%s,%s,%s,%s,%s,%s,%s)""",
                (op,center,period,seq,movement_id,field,json.dumps(before),json.dumps(after),version,previous,getattr(request,'reason',None),origin))
    result = {"id": movement_id, "version": version, "sequence": seq}
    cur.execute("UPDATE operations SET result_json=%s WHERE operation_id=%s", (json.dumps(result),op))
    return result
