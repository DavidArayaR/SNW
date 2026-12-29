import json
from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter,Request
from pydantic import BaseModel,Field,model_validator

from .auth import identity,ok
from .database import connect,Settings
from .expenses import Conflict,Forbidden,require
from .journal import record
from .periods import lock_period


class Rule(BaseModel):
    description:str=Field(min_length=1,max_length=250,pattern=r"\S")
    category:int=Field(gt=0)
    channel:int=Field(gt=0)
    amount:str=Field(pattern=r"^[1-9][0-9]{0,18}$")
    frequency:Literal["monthly","weekly","daily","yearly"]
    start:date
    end:date|None=None
    shares:dict[int,int]
    bucket:Literal["cut_amount","payable"]

    @model_validator(mode="after")
    def validate_shares(self):
        if self.end and self.end<self.start:
            raise ValueError("Fechas inválidas")
        if sum(self.shares.values())!=10000 or min(self.shares.values())<=0:
            raise ValueError("Las proporciones deben sumar 100 %")
        return self


def distribute(amount,shares):
    parts={k:amount*v//10000 for k,v in shares.items()}
    order=sorted(shares,key=lambda k:(-(amount*shares[k]%10000),k))
    for key in order[:amount-sum(parts.values())]:
        parts[key]+=1
    return parts


def following(day,rule):
    if rule.frequency in ("daily","weekly"):
        return day+timedelta(days=1 if rule.frequency=="daily" else 7)
    next_month=day.month+(12 if rule.frequency=="yearly" else 1)
    year=day.year+(next_month-1)//12
    month=(next_month-1)%12+1
    return date(year,month,min(rule.start.day,monthrange(year,month)[1]))


def authorized(cur,actor,rule):
    labels={}
    for cid in sorted(rule.shares):
        require(cur,actor,cid,("admin",))
        cur.execute("""SELECT k.name,h.name,c.code FROM catalog a JOIN centers c ON c.id=a.center_id
                       JOIN categories k ON k.id=a.category_id JOIN channels h ON h.id=a.channel_id
                       WHERE a.center_id=%s AND a.category_id=%s AND a.channel_id=%s AND a.active
                       AND k.active AND NOT k.snw_only AND h.active LOCK IN SHARE MODE""",(cid,rule.category,rule.channel))
        labels[cid]=cur.fetchone()
        if not labels[cid]:
            raise Conflict("INVALID_CATALOG")
    return labels


def generate(cfg,key,until,request=None):
    with connect(cfg) as db,db.cursor() as cur:
        cur.execute("""SELECT center_id,rule_json,next_date,active,updated_by FROM recurrences
                       WHERE id=%s FOR UPDATE""",(key,))
        row=cur.fetchone()
        if not row:
            raise Forbidden()
        owner,raw,day,enabled,actor=row
        rule=Rule.model_validate_json(raw)
        if request:
            actor,_=identity(cur,request)
        labels=authorized(cur,actor,rule)
        if not enabled or day>until or (rule.end and day>rule.end):
            return False
        month=day.replace(day=1)
        parts=distribute(int(rule.amount),rule.shares)
        for cid in sorted(parts):
            if lock_period(cur,cid,month)=="closed":
                raise Conflict("PERIOD_CLOSED")
        for cid in sorted(parts):
            amount=parts[cid]
            cut=amount if rule.bucket=="cut_amount" else 0
            ref=f"recurrence/{key}/{day}"
            cur.execute("""INSERT INTO movements(center_id,period_start,effective_date,category_id,channel_id,
                           recurrence_id,cut_amount,payable,confirmed,origin,external_ref,description,created_by,updated_by)
                           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'recurring',%s,%s,%s,%s)""",
                        (cid,month,day,rule.category,rule.channel,key,cut,amount-cut,amount,ref,rule.description,actor,actor))
            movement=cur.lastrowid
            cur.execute("INSERT INTO distributions(movement_id,center_id,amount) VALUES(%s,%s,%s)",(movement,cid,amount))
            record(cur,actor,cid,"movement",movement,"create",None,
                   dict(labels=labels[cid],reference=ref,cut_amount=str(cut),payable=str(amount-cut),
                        description=rule.description,effective_date=day),source="recurring",period=month)
        nxt=following(day,rule)
        cur.execute("UPDATE recurrences SET next_date=%s,active=%s,version=version+1 WHERE id=%s",
                    (nxt,not rule.end or nxt<=rule.end,key))
        db.commit()
        return True


def today():
    return datetime.now(ZoneInfo("America/Santiago")).date()


def routes(cfg):
    router=APIRouter(prefix="/api/centers/{center}/recurrences")

    @router.get("")
    def listing(center:int,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("SELECT id,rule_json,next_date,active,version FROM recurrences WHERE center_id=%s ORDER BY next_date",(center,))
            result=[]
            for key,raw,day,active,v in cur.fetchall():
                rule=Rule.model_validate_json(raw)
                try:
                    for cid in rule.shares:
                        require(cur,actor,cid,("admin",))
                except Forbidden:
                    continue
                result.append(dict(id=key,rule=json.loads(raw),next=day,active=active,version=v))
            return ok(result)

    @router.post("")
    def create(center:int,rule:Rule,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            if center not in rule.shares:
                raise Conflict("MISSING_CENTER")
            authorized(cur,actor,rule)
            cur.execute("""INSERT INTO recurrences(center_id,category_id,channel_id,next_date,rule_json,amount,
                           created_by,updated_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (center,rule.category,rule.channel,rule.start,rule.model_dump_json(),rule.amount,actor,actor))
            key=cur.lastrowid
            record(cur,actor,center,"recurrence",key,"create",None,rule.model_dump(mode="json"))
            db.commit()
            return ok({"id":key})

    @router.post("/{key}/{action}")
    def update(center:int,key:int,action:Literal["pause","resume","run"],version:int,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("SELECT rule_json,version,next_date,active FROM recurrences WHERE id=%s AND center_id=%s FOR UPDATE",(key,center))
            row=cur.fetchone()
            if not row or version!=row[1]:
                raise Conflict("STALE_VERSION")
            rule=Rule.model_validate_json(row[0])
            for cid in rule.shares:
                require(cur,actor,cid,("admin",))
            if action!="run":
                day=row[2]
                if action=="resume":
                    while day<today():
                        day=following(day,rule)
                    if rule.end and day>rule.end:
                        raise Conflict("ENDED")
                cur.execute("UPDATE recurrences SET active=%s,updated_by=%s,next_date=%s,version=version+1 WHERE id=%s",
                            (action=="resume",actor,day,key))
                record(cur,actor,center,"recurrence",key,action,{"active":row[3]},{"next":day,"active":action=="resume"})
                db.commit()
                return ok()
        return ok({"generated":generate(cfg,key,today(),request)})
    return router


def run_due(cfg):
    cutoff=today()
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("SELECT id FROM recurrences WHERE active AND next_date<=%s",(cutoff,))
        ids=cur.fetchall()
    blocked=[]
    for (key,) in ids:
        try:
            while generate(cfg,key,cutoff):
                pass
        except (Conflict,Forbidden):
            blocked.append(key)
    return blocked


if __name__=="__main__":
    pending=run_due(Settings.from_env())
    if pending:
        raise SystemExit(f"Recurrencias pendientes de revisión: {pending}")
