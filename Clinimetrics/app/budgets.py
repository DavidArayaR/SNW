import calendar
import hashlib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field

from .auth import identity, ok
from .database import connect
from .expenses import Conflict, Forbidden, require
from .journal import record


class Budget(BaseModel):
    category: int = Field(gt=0)
    month: date
    span: Literal["month", "year"]
    amount: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    levels: list[int] = Field(min_length=1, max_length=10)
    version: int = Field(ge=0)
    notify: bool = False


def routes(cfg):
    router = APIRouter(prefix="/api/centers/{center}/budgets")

    @router.put("")
    def configure(center: int, rule: Budget, request: Request):
        start = rule.month
        if (start.year < 1900 or start.day != 1 or rule.levels != sorted(set(rule.levels))
                or min(rule.levels) < 1 or max(rule.levels) > 500):
            raise HTTPException(422)
        if rule.span == "year":
            start = start.replace(month=1)
            end = start.replace(month=12, day=31)
        else:
            end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
        with connect(cfg) as db, db.cursor() as cur:
            actor, _ = identity(cur, request)
            require(cur, actor, center, ("admin",))
            cur.execute("""SELECT 1 FROM catalog l JOIN categories k ON k.id=l.category_id
                           WHERE l.center_id=%s AND k.id=%s AND l.active AND k.active LIMIT 1
                           LOCK IN SHARE MODE""", (center, rule.category))
            if not cur.fetchone():
                raise Conflict("INVALID_CATALOG")
            args = (center, rule.category, start, end)
            cur.execute("""SELECT id,version,amount,subscribe FROM budgets WHERE center_id=%s
                           AND category_id=%s AND starts=%s AND ends=%s FOR UPDATE""", args)
            old = cur.fetchone()
            if rule.version != (old[1] if old else 0):
                raise Conflict("STALE_VERSION")
            before = None
            if old:
                key = old[0]
                cur.execute("SELECT level_pct FROM budget_levels WHERE budget_id=%s", (key,))
                before = dict(amount=str(old[2]), subscriber=old[3], levels=[r[0] for r in cur])
                cur.execute("DELETE FROM budget_levels WHERE budget_id=%s", (key,))
            else:
                cur.execute("""SELECT COALESCE(SUM(cut_amount+payable),0) FROM movements
                               WHERE center_id=%s AND category_id=%s AND effective_date BETWEEN %s AND %s
                               AND status='active' FOR UPDATE""", args)
                spent = cur.fetchone()[0]
                cur.execute("""INSERT INTO budgets(center_id,category_id,starts,ends,amount,used_amount)
                               VALUES (%s,%s,%s,%s,%s,%s)""", (*args,rule.amount,spent))
                key = cur.lastrowid
            cur.executemany("INSERT INTO budget_levels VALUES (%s,%s)", [(key,n) for n in rule.levels])
            cur.execute("UPDATE budgets SET amount=%s,subscribe=%s,version=%s WHERE id=%s",
                        (rule.amount, actor if rule.notify else None, rule.version+1, key))
            record(cur, actor, center, "budget", key, "configure", before,
                   rule.model_dump(mode="json"), period=start, version=rule.version+1)
            db.commit()
            return ok(key)

    @router.get("")
    def listing(center: int, month: date, request: Request):
        if month.year < 1900:
            raise HTTPException(422)
        today = datetime.now(ZoneInfo("America/Santiago")).date()
        with connect(cfg) as db, db.cursor() as cur:
            actor, _ = identity(cur, request)
            require(cur, actor, center)
            cur.execute("""SELECT b.id,k.name,b.category_id,b.starts,b.ends,b.amount,b.used_amount,b.version,b.subscribe
                           FROM budgets b JOIN categories k ON k.id=b.category_id
                           WHERE center_id=%s AND %s BETWEEN starts AND ends ORDER BY k.name,ends""", (center,month))
            items = []
            for key,name,cat,start,end,amount,used,version,subscriber in cur.fetchall():
                cur.execute("SELECT level_pct FROM budget_levels WHERE budget_id=%s ORDER BY level_pct", (key,))
                levels = [r[0] for r in cur]
                cur.execute("SELECT level_pct FROM budget_alerts WHERE budget_id=%s ORDER BY level_pct", (key,))
                alerts = [r[0] for r in cur]
                days = (end-start).days+1
                elapsed = max(0,min(days,(today-start).days+1))
                projected = str(round(used*days/elapsed)) if elapsed else None
                items.append(dict(id=key, category=cat, name=name, span="year" if days>31 else "month",
                                  amount=str(amount), used=str(used), available=str(amount-used),
                                  pct=float(round(100*used/amount,2)), projected=projected, version=version,
                                  notify=subscriber==actor, subscribed=subscriber is not None, levels=levels, alerts=alerts))
            warnings = []
            start = month.replace(day=1)
            stop = min(today-timedelta(days=1),start.replace(day=calendar.monthrange(start.year,start.month)[1]))
            if stop >= start:
                cur.execute("""SELECT effective_date,SUM(cut_amount+payable) FROM movements WHERE center_id=%s
                               AND status='active' AND effective_date BETWEEN %s AND %s GROUP BY effective_date""",
                            (center,start,stop))
                daily = dict(cur.fetchall())
                if len(daily)<stop.day:
                    warnings.append(f"{stop.day-len(daily)} días sin registros hasta el {stop:%d/%m}.")
                for day,value in daily.items():
                    previous = daily.get(day-timedelta(days=1))
                    if previous and value >= 2*previous:
                        warnings.append(f"{day:%d/%m} · Gasto de al menos el doble del día anterior.")
            return ok(dict(items=items, warnings=warnings))
    return router


def send_alerts(cfg):
    from .schedules import transmit
    if not cfg.reports_enabled or not cfg.smtp_password.get_secret_value():
        return {}
    results = {}
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("""SELECT a.id FROM budget_alerts a JOIN budgets b ON a.budget_id=b.id
                       LEFT JOIN delivery_log d ON d.delivery_key=SHA2(CONCAT('budget/',a.id),256)
                       WHERE a.recipient=b.subscribe AND (d.id IS NULL OR (d.status='failed' AND d.attempts<3))""")
        ids = cur.fetchall()
        db.commit()
        for (key,) in ids:
            cur.execute("""SELECT a.recipient,b.center_id,u.email,k.name,c.code,b.starts,b.ends,a.level_pct,a.spent,a.target
                           FROM budget_alerts a JOIN budgets b ON a.budget_id=b.id JOIN users u ON u.id=a.recipient
                           JOIN categories k ON k.id=b.category_id JOIN centers c ON c.id=b.center_id
                           WHERE a.id=%s AND a.recipient=b.subscribe FOR UPDATE""", (key,))
            row = cur.fetchone()
            if not row:
                db.rollback()
                continue
            actor,center,email,name,code,start,end,pct,spent,target = row
            try:
                require(cur,actor,center,("admin",))
            except Forbidden:
                db.rollback()
                continue
            token = hashlib.sha256(f"budget/{key}".encode()).hexdigest()
            cur.execute("SELECT status,attempts FROM delivery_log WHERE delivery_key=%s FOR UPDATE",(token,))
            old = cur.fetchone()
            if old and (old[0]!="failed" or old[1]>=3):
                db.rollback()
                continue
            msg = EmailMessage()
            msg["To"],msg["From"] = email,cfg.smtp_from
            msg["Subject"] = f"CliniMetrics · Presupuesto · Umbral del {pct} % alcanzado"
            msg.set_content(f"{code} · {name} · {start} a {end}\nGasto al alcanzar el umbral: {spent} de {target} CLP.")
            cur.execute("""INSERT INTO delivery_log(email,kind,status,delivery_key,period_start,period_end,attempts)
                           VALUES (%s,'budget','sending',%s,%s,%s,1)
                           ON DUPLICATE KEY UPDATE status='sending',attempts=attempts+1""",(email,token,start,end))
            db.commit()
            results[key] = transmit(cfg,db,cur,msg,token)
    return results
