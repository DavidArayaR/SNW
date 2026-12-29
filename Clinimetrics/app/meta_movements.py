"""Una estimación diaria de WhatsApp por WABA. El importe es acumulado, no incremental."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .catalog import global_admin
from .expenses import Forbidden, require
from .journal import record
from .periods import lock_period


def apply_day(cur, actor, center, code, system, waba, day, cost, volume):
    amount = int(Decimal(cost).quantize(Decimal(1),rounding=ROUND_HALF_UP))
    if not 0 <= amount < 10**19:
        return "AMOUNT"
    ref = f"meta:{waba}:{day.isoformat()}"
    cur.execute("""SELECT id,center_id,category_id,channel_id,status,version,cut_amount,estimate,
                   confirmed,description FROM movements WHERE origin='meta' AND external_ref=%s FOR UPDATE""",(ref,))
    old = cur.fetchone()
    if not old and amount==0:
        return "ZERO"
    cur.execute("""SELECT k.id,h.id,k.name,h.name FROM catalog a
                   JOIN categories k ON k.id=a.category_id JOIN channels h ON h.id=a.channel_id
                   WHERE a.center_id=%s AND a.active AND k.active AND h.active AND h.whatsapp_api
                   AND k.code=%s AND h.code='whatsapp' AND k.snw_only=%s LOCK IN SHARE MODE""",
                (center,"bulk" if system=="SNW" else "crm",system=="SNW"))
    pair = cur.fetchone()
    if not pair:
        return "CATALOG"
    category,channel,category_name,channel_name = pair
    if old and (old[1:4]!=(center,category,channel) or old[4]!="active" or
                old[8] is not None or amount<old[6]):
        return "REVIEW"
    month=day.replace(day=1)
    if lock_period(cur,center,month)=="closed":
        return "CLOSED"
    cur.execute("""SELECT id FROM movements WHERE center_id=%s AND effective_date=%s
                   AND category_id=%s AND channel_id=%s AND status='active' AND origin<>'meta'
                   LIMIT 1 FOR UPDATE""",(center,day,category,channel))
    if cur.fetchone():
        return "OVERLAP"
    description=f"WhatsApp · {system} · {volume} mensajes · Meta API"
    paid=int(old[6]) if old else 0
    if old:
        if old[7]==amount and old[9]==description:
            return "UNCHANGED"
        key,version = old[0],old[5]+1
        before = dict(estimate=str(old[7]),payable=str(int(old[7])-paid),description=old[9])
        cur.execute("""UPDATE movements SET estimate=%s,payable=%s,description=%s,version=%s,updated_by=%s
                       WHERE id=%s""",(amount,amount-paid,description,version,actor,key))
    else:
        version,before=1,None
        cur.execute("""INSERT INTO movements(center_id,period_start,effective_date,category_id,channel_id,
                       cut_amount,payable,initial_estimate,estimate,origin,external_ref,description,created_by,updated_by)
                       VALUES (%s,%s,%s,%s,%s,0,%s,%s,%s,'meta',%s,%s,%s,%s)""",
                    (center,month,day,category,channel,amount,amount,amount,ref,description,actor,actor))
        key=cur.lastrowid
    after=dict(labels=[category_name,channel_name,code],origin="meta",effective_date=day.isoformat(),
               cut_amount=str(paid),payable=str(amount-paid),estimate=str(amount),description=description,
               messages=volume,source_cost=cost,currency="CLP")
    record(cur,actor,center,"movement",key,"estimate" if old else "create",before,after,
           source="meta",version=version,period=month)
    return "UPDATED" if old else "CREATED"


def apply_results(cur,actor,rows):
    permitted=actor and global_admin(cur,actor)
    for row in rows:
        days=row.pop("days",{})
        if row.get("error") or not days:
            continue
        if row["currency"]!="CLP":
            row["issue"]="NOT_CLP"
            continue
        cur.execute("""SELECT c.id FROM meta_accounts a JOIN centers c ON c.id=a.center_id
                       WHERE a.waba=%s AND c.code=%s AND a.system_code=%s AND c.active FOR UPDATE""",
                    (row["waba"],row["clinic"],row["system"]))
        account=cur.fetchone()
        if not account:
            row["issue"]="MAPPING"
            continue
        try:
            if not permitted:
                raise Forbidden()
            require(cur,actor,account[0],("admin",))
        except Forbidden:
            row["issue"]="NO_ADMIN"
            continue
        row["changes"]={day:apply_day(cur,actor,account[0],row["clinic"],row["system"],row["waba"],
                             date.fromisoformat(day),value["cost"],value["volume"])
                        for day,value in sorted(days.items())}
