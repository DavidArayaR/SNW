import csv
import hashlib
import io
import json
import re
from datetime import date
from uuid import uuid4

from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field

from .auth import identity, ok
from .database import connect
from .expenses import Conflict, Edit, Expense, require, save_one
from .journal import record

COLUMNS = ["fecha","categoria","canal","pagado","por_pagar","descripcion"]


class Upload(BaseModel):
    text: str = Field(min_length=1,max_length=500000)
    mapping: dict[str,str] = Field(default_factory=dict,max_length=6)
    token: str | None = Field(default=None,pattern="^[a-f0-9]{64}$")


class Reversal(BaseModel):
    reason: str = Field(min_length=1,max_length=500,pattern=r"\S")


def parse(upload):
    text=upload.text.lstrip("\ufeff")
    first=text.split("\n",1)[0]
    reader=csv.reader(io.StringIO(text,newline=""),delimiter=";" if first.count(";")>=first.count(",") else ",",strict=True)
    try:
        headers=[s.strip() for s in next(reader)]
        if not headers or len(headers)>40 or len(set(headers))!=len(headers) or not all(headers):
            raise HTTPException(422)
        mapping = dict(upload.mapping)
        if "pagado" not in mapping:
            if "corte" in mapping:
                mapping["pagado"] = mapping["corte"]
            elif "pagado" not in headers and "corte" in headers:
                mapping["pagado"] = "corte"
        names=[mapping.get(k,k) for k in COLUMNS]
        if len(set(names))!=len(names) or not set(names)<=set(headers):
            return headers,None
        rows=[]
        for values in reader:
            if not values:
                continue
            if len(rows)>=500:
                raise HTTPException(422)
            row=[values[headers.index(k)].strip() for k in names] if len(values)==len(headers) else []
            rows.append(row)
        if not rows:
            raise HTTPException(422)
        return headers,rows
    except (StopIteration,csv.Error):
        raise HTTPException(422)


def check(cur,center,rows,confirm):
    cur.execute("""SELECT a.category_id,a.channel_id,k.name,h.name FROM catalog a
                   JOIN categories k ON k.id=a.category_id JOIN channels h ON h.id=a.channel_id
                   WHERE a.center_id=%s AND a.active AND k.active AND h.active AND NOT k.snw_only
                   ORDER BY a.category_id,a.channel_id LOCK IN SHARE MODE""",(center,))
    catalog=cur.fetchall()
    allowed={(k,h) for k,h,_,_ in catalog}
    parsed=[]
    months=set()
    seen=set()
    for i,row in enumerate(rows,2):
        item=dict(line=i,values=row,errors=[])
        parsed.append(item)
        if not row:
            item["errors"].append("Cantidad de columnas incorrecta")
            continue
        day,cat,channel,cut,due,description=row
        try:
            d=date.fromisoformat(day)
            if d.isoformat()!=day or d.year<1900:
                raise ValueError
            months.add(d.replace(day=1))
        except ValueError:
            item["errors"].append("Fecha inválida")
        if not all(re.fullmatch("[1-9][0-9]{0,17}",k) for k in (cat,channel)) or (int(cat),int(channel)) not in allowed:
            item["errors"].append("Categoría o canal no habilitado")
        if not all(re.fullmatch("0|[1-9][0-9]{0,18}",k) for k in (cut,due)):
            item["errors"].append("Importes CLP inválidos")
        if len(description)>2000 or "\x00" in description:
            item["errors"].append("Descripción inválida")
        signature=(*row[:5],description.casefold())
        if signature in seen:
            item["errors"].append("Duplicado en el archivo")
        seen.add(signature)
    closed=set()
    for period in sorted(months):
        if confirm:
            cur.execute("""INSERT INTO periods(center_id,period_start) VALUES (%s,%s)
                           ON DUPLICATE KEY UPDATE center_id=center_id""",(center,period))
        cur.execute("SELECT closed_at FROM periods WHERE center_id=%s AND period_start=%s"+
                    (" FOR UPDATE" if confirm else ""),(center,period))
        state=cur.fetchone()
        if state and state[0]:
            closed.add(period)
    versions=[]
    existing={}
    for item in parsed:
        if item["errors"]:
            continue
        day,cat,channel,cut,due,description=item["values"]
        if date.fromisoformat(day).replace(day=1) in closed:
            item["errors"].append("Mes cerrado")
        bucket=(day,cat,channel)
        if bucket not in existing:
            cur.execute("""SELECT m.id,m.version,m.cut_amount,m.payable,m.description,
                           EXISTS(SELECT 1 FROM cell_locks l WHERE l.movement_id=m.id
                           AND l.expires_at>UTC_TIMESTAMP(6) LOCK IN SHARE MODE)
                           FROM movements m WHERE m.center_id=%s AND m.effective_date=%s
                           AND m.category_id=%s AND m.channel_id=%s AND m.status='active'
                           ORDER BY m.id LOCK IN SHARE MODE""",(center,day,cat,channel))
            matches={}
            locked=None
            for key,version,a,b,desc,busy in cur.fetchall():
                versions.append((key,version))
                matches[(int(a),int(b),desc.strip().casefold())]=key
                if busy:
                    locked=key
            existing[bucket]=matches,locked
        matches,locked=existing[bucket]
        duplicate=matches.get((int(cut),int(due),description.casefold()))
        if duplicate:
            item["errors"].append(f"Posible duplicado #{duplicate}")
        if locked:
            item["errors"].append(f"Edición activa #{locked}")
    cur.execute("SELECT revision FROM journal_heads WHERE center_id=%s LOCK IN SHARE MODE",(center,))
    fingerprint=hashlib.sha256(json.dumps([center,rows,versions,catalog,cur.fetchone()]).encode()).hexdigest()
    return parsed,fingerprint


def routes(cfg):
    router=APIRouter(prefix="/api/centers/{center}/imports")

    @router.get("")
    def batches(center:int,request:Request):
        with connect(cfg) as db,db.cursor() as cur:
            require(cur,identity(cur,request)[0],center,("admin",))
            cur.execute("""SELECT b.id,b.created_at,b.reversed_at,b.kept,COUNT(*) FROM import_batches b
                           JOIN import_items i ON b.id=i.batch_id WHERE b.center_id=%s
                           GROUP BY b.id,b.created_at,b.reversed_at,b.kept ORDER BY b.id DESC""",(center,))
            return ok([dict(id=k,created=str(t),reversed=bool(r),kept=n,count=c) for k,t,r,n,c in cur])

    @router.post("/preview")
    @router.post("/confirm")
    def load(center:int,request:Request,upload:Upload):
        confirm=request.url.path.endswith("/confirm")
        with connect(cfg) as db,db.cursor() as cur:
            actor,session=identity(cur,request)
            require(cur,actor,center,("admin",))
            headers,rows=parse(upload)
            if not confirm and rows is None:
                return ok(dict(headers=headers,rows=[],token=None))
            if rows is None or (confirm and not upload.token):
                raise HTTPException(422)
            if confirm:
                cur.execute("SELECT id FROM import_batches WHERE center_id=%s AND fingerprint=%s",(center,upload.token))
                previous=cur.fetchone()
                if previous:
                    return ok(previous[0])
            parsed,token=check(cur,center,rows,confirm)
            valid=not any(r["errors"] for r in parsed)
            if not confirm:
                return ok(dict(headers=headers,rows=parsed,token=token if valid else None))
            if not valid or token!=upload.token:
                raise Conflict("PREVIEW_CHANGED")
            cur.execute("INSERT INTO import_batches(center_id,actor,fingerprint) VALUES (%s,%s,%s)",(center,actor,token))
            batch=cur.lastrowid
            for i,(day,cat,channel,cut,due,desc) in enumerate(rows,2):
                data=Expense(operation_id=uuid4(),center_id=center,effective_date=day,category_id=int(cat),
                             channel_id=int(channel),cut_amount=cut,payable=due,description=desc,
                             external_ref=f"batch-{batch}-{i}")
                key=save_one(cur,actor,session,data,None,origin="import")["id"]
                cur.execute("INSERT INTO import_items VALUES (%s,%s)",(batch,key))
            record(cur,actor,center,"import",batch,"create",None,dict(count=len(rows)),source="import")
            db.commit()
            return ok(batch)

    @router.post("/{batch}/reverse")
    def reverse(center:int,batch:int,request:Request,payload:Reversal):
        with connect(cfg) as db,db.cursor() as cur:
            actor,session=identity(cur,request)
            require(cur,actor,center,("admin",))
            cur.execute("SELECT reversed_at,kept FROM import_batches WHERE id=%s AND center_id=%s FOR UPDATE",(batch,center))
            row=cur.fetchone()
            if not row:
                raise HTTPException(404)
            if row[0]:
                return ok(row[1])
            cur.execute("""SELECT m.id,m.version,m.center_id FROM import_items i JOIN movements m ON i.movement_id=m.id
                           WHERE i.batch_id=%s ORDER BY m.period_start,m.id FOR UPDATE""",(batch,))
            kept=0
            for key,version,clinic in cur.fetchall():
                if version!=1 or clinic!=center:
                    kept+=1
                    continue
                change=Edit(operation_id=uuid4(),center_id=center,version=version,field="status",
                            value="void",reason=payload.reason)
                save_one(cur,actor,session,change,key)
            cur.execute("UPDATE import_batches SET reversed_at=UTC_TIMESTAMP(),kept=%s WHERE id=%s",(kept,batch))
            record(cur,actor,center,"import",batch,"reverse",None,dict(kept=kept),reason=payload.reason,source="import")
            db.commit()
            return ok(kept)
    return router
