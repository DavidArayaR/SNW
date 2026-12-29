from typing import Literal
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .database import connect
from .expenses import Forbidden, Conflict, require
from .auth import identity, ok
from .journal import record

Kind = Literal["centers","categories","channels","subcategories"]
TABLES = ("centers","categories","channels","subcategories")


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1,max_length=160)
    code: str = Field(min_length=1,max_length=32)
    color: str = Field(pattern="^#[0-9a-fA-F]{6}$")
    sort_order: int = Field(ge=0,le=99999)
    active: bool
    category_id: int | None = Field(default=None,gt=0)


class Link(BaseModel):
    category_id: int = Field(gt=0)
    channel_id: int = Field(gt=0)
    active: bool


def rows(cur):
    names = [d[0] for d in cur.description]
    return [dict(zip(names,r)) for r in cur.fetchall()]


def global_admin(cur,actor):
    cur.execute("""SELECT c.id FROM centers c WHERE NOT EXISTS
                   (SELECT 1 FROM memberships m JOIN roles r ON r.id=m.role_id
                    WHERE m.center_id=c.id AND m.user_id=%s AND r.code='admin') LIMIT 1""",(actor,))
    return cur.fetchone() is None


def routes(cfg):
    router = APIRouter(prefix="/api/centers/{center}/catalog")

    @router.get("")
    def catalog(center:int,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            admin = require(cur,actor,center) == "admin"
            data = {"global_admin":admin and global_admin(cur,actor)}
            if admin:
                cur.execute("""SELECT c.* FROM centers c JOIN memberships m ON c.id=m.center_id
                               JOIN roles r ON r.id=m.role_id WHERE m.user_id=%s AND r.code='admin'
                               ORDER BY c.sort_order,c.id""",(actor,))
                data["centers"] = rows(cur)
            cur.execute("SELECT category_id,channel_id,active FROM catalog WHERE center_id=%s",(center,))
            data["links"] = rows(cur)
            for table in TABLES[1:]:
                cur.execute(f"SELECT * FROM {table} ORDER BY sort_order,id")
                data[table] = rows(cur)
            if not admin:
                cats = {r["id"] for r in data["categories"] if r["active"]}
                channels = {r["id"] for r in data["channels"] if r["active"]}
                links = [r for r in data["links"] if r["active"] and r["category_id"] in cats
                         and r["channel_id"] in channels]
                data["links"] = links
                for table,field in (("categories","category_id"),("channels","channel_id")):
                    data[table] = [r for r in data[table] if any(x[field]==r["id"] for x in links)]
                data["subcategories"] = [r for r in data["subcategories"] if r["active"]
                                         and any(x["category_id"]==r["category_id"] for x in links)]
            return ok(data)

    @router.put("/links")
    def link(center:int,payload:Link,request:Request):
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            require(cur,actor,center,("admin",))
            key = (center,payload.category_id,payload.channel_id)
            cur.execute("""SELECT active FROM catalog WHERE center_id=%s AND category_id=%s
                           AND channel_id=%s FOR UPDATE""",key)
            previous = cur.fetchone()
            cur.execute("""INSERT INTO catalog(center_id,category_id,channel_id,active) VALUES (%s,%s,%s,%s)
                           ON DUPLICATE KEY UPDATE active=VALUES(active)""",(*key,payload.active))
            record(cur,actor,center,"catalog",payload.category_id,"link",
                   dict(payload.model_dump(),active=bool(previous[0])) if previous else None,payload.model_dump())
            db.commit()
        return ok()

    @router.post("/{kind}")
    @router.put("/{kind}/{key}")
    def change(center:int,kind:Kind,payload:Item,request:Request,key:int|None=None):
        if (request.method=="POST" and key is not None) or kind not in TABLES:
            raise HTTPException(400)
        with connect(cfg) as db, db.cursor() as cur:
            actor,_ = identity(cur,request)
            require(cur,actor,center,("admin",))
            shared = global_admin(cur,actor)
            values = payload.model_dump(exclude={"category_id"})
            before = None
            if key is not None:
                cur.execute(f"SELECT * FROM {kind} WHERE id=%s FOR UPDATE",(key,))
                found = rows(cur)
                if not found:
                    raise HTTPException(404)
                before = found[0]
            if kind=="centers":
                if before:
                    cur.execute("""SELECT 1 FROM memberships m JOIN roles r ON r.id=m.role_id
                                   WHERE m.center_id=%s AND m.user_id=%s AND r.code='admin'""",(key,actor))
                    if not cur.fetchone():
                        raise Forbidden()
                    if key==center and not payload.active:
                        raise Conflict("SWITCH_CENTER_FIRST")
                elif not shared or not payload.active:
                    raise Forbidden()
            elif not shared:
                raise Forbidden()
            elif kind=="subcategories":
                if not payload.category_id or (before and before["category_id"]!=payload.category_id):
                    raise Conflict("INVALID_PARENT")
                values["category_id"] = payload.category_id
            if before:
                assignments = ",".join(f"{column}=%s" for column in values)
                cur.execute(f"UPDATE {kind} SET {assignments} WHERE id=%s",(*values.values(),key))
            else:
                columns = ",".join(values)
                marks = ",".join(["%s"]*len(values))
                cur.execute(f"INSERT INTO {kind} ({columns}) VALUES ({marks})",tuple(values.values()))
                key = cur.lastrowid
                if kind=="centers":
                    cur.execute("INSERT INTO memberships SELECT %s,%s,id FROM roles WHERE code='admin'",(actor,key))
            if kind=="centers":
                targets = [key]
            else:
                cur.execute("SELECT id FROM centers ORDER BY id")
                targets = [r[0] for r in cur]
            for target in targets:
                record(cur,actor,target,kind,key,"update" if before else "create",before,values)
            db.commit()
            return ok({"id":key})

    return router
