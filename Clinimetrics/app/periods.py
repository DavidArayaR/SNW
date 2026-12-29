from datetime import date
from typing import Literal
from uuid import UUID
import hashlib
import json

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .auth import identity, ok
from .database import connect
from .expenses import Conflict, require
from .journal import record


class PeriodEdit(BaseModel):
    state: Literal["review","closed","reopened","open"]
    previous: Literal["open","review","closed","reopened"]
    reason: str = Field(default="",max_length=500)


class Move(BaseModel):
    operation_id: UUID
    version: int = Field(gt=0)
    target: int = Field(gt=0)
    day: date
    reason: str = Field(min_length=1,max_length=500,pattern=r"\S")


def lock_period(cur, center, month):
    cur.execute("""INSERT INTO periods(center_id,period_start) VALUES (%s,%s)
                   ON DUPLICATE KEY UPDATE center_id=center_id""",(center,month))
    cur.execute("SELECT state FROM periods WHERE center_id=%s AND period_start=%s FOR UPDATE",(center,month))
    return cur.fetchone()[0]


def routes(cfg):
    router=APIRouter(prefix="/api/centers/{center}")

    @router.put("/periods/{month}")
    def transition(center:int,month:date,payload:PeriodEdit,request:Request):
        month=month.replace(day=1)
        allowed={"open":{"review","closed"},"review":{"open","closed"},
                 "closed":{"reopened"},"reopened":{"review","closed"}}
        with connect(cfg) as db, db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            old=lock_period(cur,center,month)
            state=payload.state
            if old!=payload.previous or state not in allowed[old]:
                raise Conflict("PERIOD_CHANGED")
            if state=="reopened" and not payload.reason.strip():
                raise Conflict("REASON_REQUIRED")
            closing=state=="closed"
            cur.execute("""UPDATE periods SET state=%s,closed_at=IF(%s,UTC_TIMESTAMP(6),NULL),
                           closed_by=IF(%s,%s,NULL) WHERE center_id=%s AND period_start=%s""",
                        (state,closing,closing,actor,center,month))
            if closing:
                cur.execute("""DELETE l FROM cell_locks l JOIN movements m ON l.movement_id=m.id
                               WHERE m.center_id=%s AND m.period_start=%s""",(center,month))
            record(cur,actor,center,"period",month.year*100+month.month,state,old,state,
                   period=month,reason=payload.reason)
            db.commit()
            return ok({"state":state})

    @router.post("/move/{movement}")
    def move(center:int,movement:int,payload:Move,request:Request):
        target=payload.target
        dest=payload.day.replace(day=1)
        op=str(payload.operation_id)
        digest=hashlib.sha256(f"move:{movement}:{payload.model_dump_json()}".encode()).digest()
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            for clinic in sorted({center,target}):
                require(cur,actor,clinic,("admin","editor"))
            cur.execute("SELECT user_id,center_id,request_hash,result_json FROM operations WHERE operation_id=%s",(op,))
            last=cur.fetchone()
            if last:
                if last[:3]!=(actor,center,digest):
                    raise Conflict("OPERATION_REUSED")
                return ok(json.loads(last[3]))
            cur.execute("SELECT period_start FROM movements WHERE center_id=%s AND id=%s",(center,movement))
            row=cur.fetchone()
            if not row:
                raise Conflict("STALE_VERSION")
            origin=row[0]
            for cid,period in sorted({(center,origin),(target,dest)}):
                if lock_period(cur,cid,period)=="closed":
                    raise Conflict("PERIOD_CLOSED")
            cur.execute("""SELECT effective_date,category_id,channel_id,version,cut_amount,payable
                           FROM movements WHERE id=%s AND center_id=%s AND status='active'
                           AND origin='manual' FOR UPDATE""",(movement,center))
            row=cur.fetchone()
            if not row or row[3]!=payload.version:
                raise Conflict("STALE_VERSION")
            if row[0]==payload.day and center==target:
                raise Conflict("SAME_DESTINATION")
            cur.execute("SELECT 1 FROM cell_locks WHERE movement_id=%s AND expires_at>UTC_TIMESTAMP(6) FOR UPDATE",(movement,))
            if cur.fetchone():
                raise Conflict("CELL_LOCKED")
            cur.execute("""SELECT c.code FROM catalog a JOIN centers c ON a.center_id=c.id
                           JOIN categories k ON k.id=a.category_id JOIN channels h ON h.id=a.channel_id
                           WHERE a.center_id=%s AND a.category_id=%s AND a.channel_id=%s AND a.active
                           AND k.active AND h.active LOCK IN SHARE MODE""",(target,row[1],row[2]))
            dest_row=cur.fetchone()
            if not dest_row:
                raise Conflict("INVALID_CATALOG")
            cur.execute("""UPDATE movements SET center_id=%s,effective_date=%s,period_start=%s,
                           version=version+1,updated_by=%s WHERE id=%s""",(target,payload.day,dest,actor,movement))
            result={"id":movement,"version":row[3]+1}
            before=dict(center=center,date=row[0])
            after=dict(center=target,date=payload.day,cut_amount=str(row[4]),payable=str(row[5]))
            record(cur,actor,center,"movement",movement,"move",before,after,period=origin,op=op,
                   digest=digest,result=result,reason=payload.reason,source="manual",version=row[3]+1)
            if (center,origin)!=(target,dest):
                record(cur,actor,target,"movement",movement,"arrival",None,after,period=dest,
                       reason=payload.reason,source="manual",version=row[3]+1)
            db.commit()
            return ok(result)
    return router
