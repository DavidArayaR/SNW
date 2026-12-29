import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Query

from .auth import identity, ok
from .database import connect
from .expenses import require


def routes(cfg):
    router = APIRouter()

    @router.get("/api/centers/{center}/history")
    def history(center: int, request: Request, actor: int | None = None,
                start: datetime | None = None, end: datetime | None = None,
                action: str | None = None, entity: str | None = None,
                key: int | None = None, before: int | None = None,
                limit: int = Query(default=100, ge=1, le=250)):
        with connect(cfg) as db, db.cursor() as cur:
            require(cur,identity(cur,request)[0],center,("admin",))
            filters = ["j.center_id=%s"]
            args = [center]
            for condition,value in (("o.user_id=",actor),("j.field_name=",action),("j.entity=",entity),
                                    ("j.entity_id=",key),("j.id<",before),("j.created_at>=",start),
                                    ("j.created_at<=",end)):
                if value is None:
                    continue
                if isinstance(value,datetime):
                    if value.tzinfo is None:
                        value=value.replace(tzinfo=ZoneInfo("America/Santiago"))
                    value=value.astimezone(timezone.utc).replace(tzinfo=None)
                filters.append(condition+"%s")
                args.append(value)
            cur.execute("""SELECT j.id,j.created_at,o.user_id,u.name,j.entity,j.entity_id,j.field_name,
                           j.before_json,j.after_json,j.source,j.reason,j.operation_id,j.version,
                           j.reverses_id,j.center_id FROM changes j JOIN operations o
                           ON o.operation_id=j.operation_id JOIN users u ON u.id=o.user_id WHERE """
                        +" AND ".join(filters)+" ORDER BY j.id DESC LIMIT %s",(*args,limit))
            return ok([dict(id=i,time=ts.isoformat()+"Z",actor=user,name=name,entity=kind,key=key,
                            action=field,before=json.loads(old) if old else None,after=json.loads(new),
                            source=source,reason=why,operation=op,version=v,reverses=rev,center=c)
                       for i,ts,user,name,kind,key,field,old,new,source,why,op,v,rev,c in cur])
    return router
