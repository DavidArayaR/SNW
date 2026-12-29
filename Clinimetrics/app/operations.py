"""Estado operativo de solo lectura. No incluye contenidos, usuarios ni secretos."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .database import Settings, check_database, connect, migrations


def inspect_status(cfg):
    if not check_database(cfg):
        return {"estado":"migraciones_pendientes"}
    now=datetime.now(timezone.utc)
    day=now.astimezone(ZoneInfo("America/Santiago")).date()
    with connect(cfg) as db, db.cursor() as cur:
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")

        def count(sql,args=()):
            cur.execute(sql,args)
            return cur.fetchone()[0]

        events=count("SELECT COUNT(*) FROM changes")
        gaps=count("""SELECT COUNT(*) FROM sync_points s LEFT JOIN
                      (SELECT center_id,period_start,COUNT(*) n,MAX(seq) last_seq FROM changes
                       GROUP BY center_id,period_start) c USING(center_id,period_start)
                      WHERE s.last_seq<>COALESCE(c.n,0) OR s.last_seq<>COALESCE(c.last_seq,0)""")
        due=count("SELECT COUNT(*) FROM recurrences WHERE active AND next_date<=%s",(day,))
        cur.execute("SELECT status,COUNT(*) FROM delivery_log GROUP BY status")
        mail=dict(cur.fetchall())
        scheduled=count("SELECT COUNT(*) FROM report_schedules WHERE active")
        enabled=bool(cfg.reports_enabled and cfg.smtp_password.get_secret_value())
        alerts=count("""SELECT COUNT(*) FROM budget_alerts a JOIN budgets b ON b.id=a.budget_id
                        LEFT JOIN delivery_log d ON d.delivery_key=SHA2(CONCAT('budget/',a.id),256)
                        WHERE a.recipient=b.subscribe AND d.id IS NULL""")
    review=bool(gaps or due or alerts or (scheduled and not enabled) or
                any(mail.get(k) for k in ("uncertain","failed","sending")))
    return dict(estado="revisar" if review else "ok",corte_utc=now.isoformat(),migraciones=len(migrations()),
                eventos=events,secuencias_inconsistentes=gaps,recurrencias_vencidas=due,
                correo_habilitado=enabled,
                entregas=mail,programaciones_activas=scheduled,avisos_por_procesar=alerts)


if __name__=="__main__":
    try:
        from .configuration import runtime
        status=inspect_status(runtime(Settings.from_env()))
    except Exception as exc:
        print(json.dumps({"estado":"error","tipo":type(exc).__name__}))
        raise SystemExit(1)
    print(json.dumps(status,ensure_ascii=True))
    raise SystemExit({"ok":0,"revisar":2}.get(status["estado"],1))
