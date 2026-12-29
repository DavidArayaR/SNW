import hashlib
import html
import json
import smtplib
import ssl
from datetime import date,datetime,timedelta
from email.message import EmailMessage
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter,Request,HTTPException
from pydantic import Field,field_validator

from .auth import Address,identity,ok
from .database import Settings,connect
from .expenses import require,Forbidden,Conflict
from .journal import record
from .reports import snapshot,export

SANTIAGO=ZoneInfo("America/Santiago")


class Schedule(Address):
    name:str=Field(min_length=1,max_length=120,pattern=r"\S")
    frequency:Literal["daily","weekly","monthly"]
    clock:str=Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    fmt:Literal["pdf","csv","xlsx"]
    category:int|None=Field(default=None,gt=0)

    @field_validator("email")
    @classmethod
    def single_address(cls,value):
        if any(char in value for char in ",;:()[]\\\""):
            raise ValueError("Destinatario inválido")
        return value


def dates(day,freq):
    if freq=="weekly":
        end=day-timedelta(days=day.weekday()+1)
        return end-timedelta(days=6),end
    if freq=="monthly":
        end=day.replace(day=1)-timedelta(days=1)
        return end.replace(day=1),end
    return day-timedelta(days=1),day-timedelta(days=1)


def prepare(cur,actor,center,rule,day):
    require(cur,actor,center,("admin",))
    start,end=dates(day,rule.frequency)
    data=snapshot(cur,actor,[center],start,end,rule.category)
    alerts=[]
    if len(data["groups"]["daily"])<(end-start).days+1:
        alerts.append("Hay días sin registros.")
    if data["pending"]:
        alerts.append("Hay estimaciones pendientes de confirmación.")
    return data,alerts


def message(cfg,rule,data,alerts):
    msg=EmailMessage()
    msg["From"]=cfg.smtp_from
    msg["To"]=rule.email
    msg["Subject"]=f"CliniMetrics · {data['start']} al {data['end']}"
    lines=[f"Hola, {rule.name}.",f"Total CLP {data['total']}",f"Corte UTC {data['cutoff']}",*alerts]
    msg.set_content("\n".join(lines))
    msg.add_alternative("<h2>Informe de gastos</h2>"+"".join("<p>"+html.escape(v)+"</p>" for v in lines),subtype="html")
    raw,mime=export(data,rule.fmt)
    main,sub=mime.split("/")
    msg.add_attachment(raw,maintype=main,subtype=sub,filename=f"gastos-{data['end']}.{rule.fmt}")
    return msg


def deliver(cfg,key,now):
    if not cfg.reports_enabled or not cfg.smtp_password.get_secret_value():
        return "disabled"
    with connect(cfg) as db,db.cursor() as cur:
        cur.execute("""SELECT center_id,schedule_json,updated_by FROM report_schedules
                       WHERE id=%s AND active FOR UPDATE""",(key,))
        row=cur.fetchone()
        if not row:
            return "paused"
        center,raw,actor=row
        rule=Schedule.model_validate_json(raw)
        cur.execute("SELECT email FROM report_recipients WHERE schedule_id=%s AND email=%s FOR UPDATE",(key,rule.email))
        if not cur.fetchone():
            return "revoked"
        local=now.astimezone(SANTIAGO)
        if local.strftime("%H:%M")<rule.clock:
            return "early"
        start,end=dates(local.date(),rule.frequency)
        token=hashlib.sha256(f"{key}/{rule.email}/{start}/{end}".encode()).hexdigest()
        cur.execute("SELECT status,attempts FROM delivery_log WHERE delivery_key=%s FOR UPDATE",(token,))
        previous=cur.fetchone()
        if previous and (previous[0]!="failed" or previous[1]>=3):
            return previous[0]
        data,alerts=prepare(cur,actor,center,rule,local.date())
        msg=message(cfg,rule,data,alerts)
        cur.execute("""INSERT INTO delivery_log(schedule_id,email,kind,status,delivery_key,period_start,period_end,
                       snapshot_at,attempts) VALUES (%s,%s,'report','sending',%s,%s,%s,%s,1)
                       ON DUPLICATE KEY UPDATE status='sending',attempts=attempts+1,snapshot_at=VALUES(snapshot_at)""",
                    (key,rule.email,token,start,end,data["cutoff"]))
        db.commit()
        return transmit(cfg,db,cur,msg,token)


def transmit(cfg,db,cur,msg,token):
    state="failed"
    detail=None
    try:
        with smtplib.SMTP(cfg.smtp_host,cfg.smtp_port,timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(cfg.smtp_user,cfg.smtp_password.get_secret_value())
            state="uncertain"
            smtp.send_message(msg)
            state="sent"
    except OSError as exc:
        detail=type(exc).__name__
    cur.execute("UPDATE delivery_log SET status=%s,detail=%s WHERE delivery_key=%s",(state,detail,token))
    db.commit()
    return state


def run_mail(cfg,now=None):
    now=now or datetime.now(SANTIAGO)
    with connect(cfg) as db,db.cursor() as cur:
        cur.execute("SELECT id FROM report_schedules WHERE active")
        keys=cur.fetchall()
    results={}
    for (key,) in keys:
        try:
            results[key]=deliver(cfg,key,now)
        except Forbidden:
            results[key]="revoked"
    return results


def routes(cfg):
    router=APIRouter(prefix="/api/centers/{center}/schedules")

    @router.get("")
    def listing(center:int,request:Request):
        from .configuration import runtime
        with connect(cfg) as db,db.cursor() as cur:
            require(cur,identity(cur,request)[0],center,("admin",))
            cur.execute("""SELECT r.id,r.schedule_json,r.active,
                           (SELECT status FROM delivery_log l WHERE l.schedule_id=r.id ORDER BY id DESC LIMIT 1)
                           FROM report_schedules r WHERE center_id=%s ORDER BY r.id""",(center,))
            current=runtime(cfg)
            return ok(dict(enabled=current.reports_enabled and bool(current.smtp_password.get_secret_value()),
                           rules=[dict(id=i,rule=json.loads(raw),active=a,last=s) for i,raw,a,s in cur]))

    @router.post("/preview")
    def preview(center:int,rule:Schedule,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            data,alerts=prepare(cur,identity(cur,request)[0],center,rule,datetime.now(SANTIAGO).date())
            return ok(dict(start=data["start"],end=data["end"],total=str(data["total"]),alerts=alerts))

    @router.post("")
    def create(center:int,rule:Schedule,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("""INSERT INTO report_schedules(center_id,schedule_json,active,created_by,updated_by)
                           VALUES(%s,%s,0,%s,%s)""",(center,rule.model_dump_json(),actor,actor))
            key=cur.lastrowid
            cur.execute("INSERT INTO report_recipients VALUES (%s,%s)",(key,rule.email))
            record(cur,actor,center,"schedule",key,"create",None,{"frequency":rule.frequency,"active":False})
            db.commit()
            return ok({"id":key})

    @router.put("/{key}")
    def toggle(center:int,key:int,active:bool,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            actor,_=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("SELECT active FROM report_schedules WHERE center_id=%s AND id=%s FOR UPDATE",(center,key))
            row=cur.fetchone()
            if not row:
                raise HTTPException(404)
            cur.execute("UPDATE report_schedules SET active=%s,version=version+1,updated_by=%s WHERE id=%s",
                        (active,actor,key))
            record(cur,actor,center,"schedule",key,"toggle",bool(row[0]),active)
            db.commit()
            return ok()
    return router


if __name__=="__main__":
    from .budgets import send_alerts
    from .configuration import runtime
    cfg=runtime(Settings.from_env())
    if not cfg.reports_enabled or not cfg.smtp_password.get_secret_value():
        raise SystemExit('Configura el correo y activa los informes en Configuración.')
    reports,alerts=run_mail(cfg),send_alerts(cfg)
    print(reports,alerts)
    if any(state in {"failed","uncertain","sending","revoked","disabled"}
           for state in (*reports.values(),*alerts.values())):
        raise SystemExit(2)
