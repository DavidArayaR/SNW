from datetime import date, timedelta
from calendar import monthrange
from typing import Literal
from uuid import UUID
import hashlib
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .auth import identity, ok
from .database import connect
from .expenses import Conflict, Edit, require, save_one
from .journal import record


class Lease(BaseModel):
    field: Literal["cut_amount", "payable", "description"]
    lease: UUID
    release: bool = False


class Cell(Edit):
    movement_id: int = Field(gt=0)
    field: Literal["cut_amount", "payable", "description"]


class Batch(BaseModel):
    cells: list[Cell] = Field(min_length=1, max_length=100)


class Note(BaseModel):
    body: str = Field(max_length=8000)
    version: int = Field(ge=0)
    operation_id: UUID


def failure(code, **details):
    return JSONResponse({"data":None,"error":{"code":code,**details}},status_code=409)


def routes(cfg):
    router = APIRouter(prefix="/api/centers/{center}")

    @router.post("/locks/{movement}")
    def lock(center:int, movement:int, item:Lease, request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,session = identity(cur,request)
            require(cur,actor,center,("admin","editor"))
            key = (movement,item.field,session,str(item.lease))
            if item.release:
                cur.execute("""DELETE FROM cell_locks WHERE movement_id=%s AND field_name=%s
                               AND session_id=%s AND lease=%s""",key)
                db.commit()
                return ok()
            cur.execute("""SELECT m.version,m.cut_amount,m.payable,m.description FROM movements m
                           JOIN periods p USING(center_id,period_start)
                           WHERE m.id=%s AND m.center_id=%s AND m.status='active' AND m.origin IN ('manual','import')
                           AND p.closed_at IS NULL FOR UPDATE""",(movement,center))
            row = cur.fetchone()
            if not row:
                return failure("NOT_EDITABLE")
            cur.execute("""SELECT l.session_id,l.lease,u.name FROM cell_locks l JOIN sessions s ON l.session_id=s.id
                           JOIN users u ON u.id=s.user_id WHERE movement_id=%s AND field_name=%s
                           AND l.expires_at>UTC_TIMESTAMP(6) AND s.revoked_at IS NULL
                           AND s.expires_at>UTC_TIMESTAMP() AND u.active""",key[:2])
            holder = cur.fetchone()
            if holder and holder[:2]!=key[2:]:
                return failure("CELL_LOCKED",owner=holder[2])
            cur.execute("""INSERT INTO cell_locks(movement_id,field_name,session_id,lease,expires_at)
                           VALUES (%s,%s,%s,%s,UTC_TIMESTAMP(6)+INTERVAL 30 SECOND)
                           ON DUPLICATE KEY UPDATE session_id=VALUES(session_id),lease=VALUES(lease),
                           expires_at=VALUES(expires_at)""",key)
            db.commit()
            value = dict(zip(("cut_amount","payable","description"),row[1:]))[item.field]
            return ok({"version":row[0],"value":str(value)})

    @router.post("/batch")
    def batch(center:int, payload:Batch, request:Request):
        cells = payload.cells
        if (any(c.center_id!=center for c in cells) or
                len({(c.movement_id,c.field) for c in cells})!=len(cells) or
                len({c.operation_id for c in cells})!=len(cells)):
            raise Conflict("INVALID_RANGE")
        with connect(cfg) as db, db.cursor() as cur:
            actor,session = identity(cur,request)
            require(cur,actor,center,("admin","editor"))
            results = [None]*len(cells)
            baseline={}
            for index,item in sorted(enumerate(cells),key=lambda pair:pair[1].movement_id):
                try:
                    if item.reason in ("undo","redo") and item.movement_id not in baseline:
                        cur.execute("SELECT version FROM movements WHERE id=%s AND center_id=%s FOR UPDATE",
                                    (item.movement_id,center))
                        current=cur.fetchone()
                        cur.execute("SELECT 1 FROM operations WHERE operation_id=%s",(str(item.operation_id),))
                        if not cur.fetchone() and current!=(item.version,):
                            raise Conflict("STALE_VERSION")
                        baseline[item.movement_id]=item.version
                    results[index] = save_one(cur,actor,session,item,item.movement_id)
                except Conflict as exc:
                    cur.execute("""SELECT m.version,m.cut_amount,m.payable,m.description,u.name,m.updated_at
                                   FROM movements m JOIN users u ON u.id=m.updated_by
                                   WHERE m.id=%s AND m.center_id=%s FOR UPDATE""",(item.movement_id,center))
                    row=cur.fetchone()
                    detail={}
                    if row:
                        value=dict(zip(("cut_amount","payable","description"),row[1:4]))[item.field]
                        detail=dict(version=row[0],current=str(value),author=row[4],time=row[5].isoformat()+"Z")
                    db.rollback()
                    return failure(str(exc),index=index,field=item.field,movement=item.movement_id,**detail)
            db.commit()
            return ok(results)

    @router.get("/days/{day}")
    def day_info(center:int,day:date,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center)
            cur.execute("SELECT state FROM periods WHERE center_id=%s AND period_start=%s",(center,day.replace(day=1)))
            state=cur.fetchone()
            cur.execute("""SELECT n.body,n.version,u.name,n.updated_at FROM daily_notes n
                           JOIN users u ON n.updated_by=u.id WHERE center_id=%s AND effective_date=%s""",(center,day))
            row=cur.fetchone()
            return ok(dict(state=state[0] if state else "open",body=row[0] if row else "",
                           version=row[1] if row else 0,author=row[2] if row else "",
                           time=row[3].isoformat()+"Z" if row else None))

    @router.put("/days/{day}")
    def note(center:int,day:date,payload:Note,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin","editor"))
            period=day.replace(day=1)
            op=str(payload.operation_id)
            digest=hashlib.sha256(f"note:{day}:{payload.model_dump_json()}".encode()).digest()
            cur.execute("""INSERT INTO periods(center_id,period_start) VALUES (%s,%s)
                           ON DUPLICATE KEY UPDATE center_id=center_id""",(center,period))
            cur.execute("SELECT user_id,center_id,request_hash,result_json FROM operations WHERE operation_id=%s FOR UPDATE",(op,))
            prior=cur.fetchone()
            if prior:
                if prior[:3]!=(actor,center,digest):
                    raise Conflict("OPERATION_REUSED")
                return ok(json.loads(prior[3]))
            cur.execute("SELECT closed_at FROM periods WHERE center_id=%s AND period_start=%s FOR UPDATE",(center,period))
            if cur.fetchone()[0]:
                raise Conflict("PERIOD_CLOSED")
            cur.execute("SELECT id,body,version FROM daily_notes WHERE center_id=%s AND effective_date=%s FOR UPDATE",(center,day))
            old=cur.fetchone()
            if payload.version!=(old[2] if old else 0):
                return failure("STALE_VERSION",current=old[1] if old else "",version=old[2] if old else 0)
            if old:
                key=old[0]
                cur.execute("UPDATE daily_notes SET body=%s,version=version+1,updated_by=%s WHERE id=%s",
                            (payload.body,actor,key))
            else:
                cur.execute("""INSERT INTO daily_notes(center_id,effective_date,body,created_by,updated_by)
                               VALUES (%s,%s,%s,%s,%s)""",(center,day,payload.body,actor,actor))
                key=cur.lastrowid
            result=dict(version=payload.version+1)
            record(cur,actor,center,"note",key,"body",old[1] if old else None,payload.body,
                   period=period,op=op,digest=digest,result=result,version=result["version"],source="manual")
            db.commit()
            return ok(result)
    @router.get("/summary")
    def summary(center:int, day:date, request:Request, mode:Literal["day","week","month","year"]="day",
                all_centers:bool=False, category:int|None=None, channel:int|None=None):
        start=end=day
        if mode=="week":
            start=day-timedelta(days=day.weekday())
            end=start+timedelta(days=6)
        elif mode=="month":
            start=day.replace(day=1)
            end=day.replace(day=monthrange(day.year,day.month)[1])
        elif mode=="year":
            start=day.replace(month=1,day=1)
            end=day.replace(month=12,day=31)
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center)
            source=""" FROM movements m JOIN centers c ON c.id=m.center_id
                     JOIN memberships a ON a.center_id=c.id AND a.user_id=%s
                     JOIN categories k ON k.id=m.category_id
                     WHERE c.active AND m.status='active' AND m.effective_date BETWEEN %s AND %s
                     AND (%s OR m.center_id=%s) AND (%s IS NULL OR m.category_id=%s)
                     AND (%s IS NULL OR m.channel_id=%s)"""
            args=(actor,start,end,all_centers,center,category,category,channel,channel)
            cur.execute("""SELECT COUNT(DISTINCT effective_date),COALESCE(SUM(confirmed),0),
                           COALESCE(SUM(IF(confirmed IS NULL,estimate,0)),0)"""+source,args)
            days,confirmed,estimated=cur.fetchone()
            period="LEFT(m.effective_date,7)" if mode=="year" else "CAST(m.effective_date AS CHAR)"
            cur.execute(f"""SELECT {period} AS bucket,c.id,c.code,k.name,SUM(m.cut_amount),SUM(m.payable)"""
                        +source+" GROUP BY bucket,c.id,c.code,k.id,k.name ORDER BY bucket,c.id,k.name",args)
            return ok(dict(days=days,calendar_days=(end-start).days+1,confirmed=str(confirmed),
                           estimated=str(estimated),groups=[dict(period=p,center=i,clinic=c,category=k,
                           cut=str(cut),due=str(due)) for p,i,c,k,cut,due in cur]))

    return router
