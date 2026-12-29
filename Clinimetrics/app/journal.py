import hashlib
import json
from uuid import uuid4


def order_commit(cur,center):
    # Mantener el orden de confirmación por centro aun si se escriben dos periodos.
    cur.execute("""INSERT INTO journal_heads(center_id,revision) VALUES (%s,1)
                   ON DUPLICATE KEY UPDATE revision=revision+1""",(center,))


def record(cur, actor, center, entity, key, action, before, after, *, reason=None, period=None, op=None, digest=None, result=None, version=1, source='admin'):
    order_commit(cur,center)
    op = op or str(uuid4())
    payload = json.dumps(after, default=str)
    cur.execute("""INSERT INTO operations(operation_id,user_id,center_id,request_hash,result_json)
                   VALUES (%s,%s,%s,%s,%s)""",
                (op,actor,center,digest or hashlib.sha256(payload.encode()).digest(),json.dumps(result or {})))
    cur.execute("SELECT CAST(DATE_FORMAT(UTC_TIMESTAMP(),'%Y-%m-01') AS DATE)")
    month = period or cur.fetchone()[0]
    cur.execute("""INSERT INTO sync_points(center_id,period_start,last_seq) VALUES (%s,%s,1)
                   ON DUPLICATE KEY UPDATE last_seq=last_seq+1""", (center,month))
    cur.execute("""INSERT INTO changes(operation_id,center_id,period_start,seq,entity,entity_id,
                   field_name,before_json,after_json,source,reason,version)
                   SELECT %s,center_id,period_start,last_seq,%s,%s,%s,%s,%s,%s,%s,%s FROM sync_points
                   WHERE center_id=%s AND period_start=%s""",
                (op,entity,key,action,json.dumps(before,default=str),payload,source,reason,version,center,month))
