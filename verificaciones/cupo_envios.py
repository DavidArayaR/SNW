"""Medición reproducible con MariaDB temporal de XAMPP, sin envíos ni datos reales."""
from pathlib import Path
import sys
import time
import datetime

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from prueba_rendimiento import temporal, db, procesos


def probar(conectar):
    db.conectar = conectar
    db._cargar_config = lambda: (dict(db.CONFIG_DEFAULTS, wa_messaging_limit_24h="100000"), True)
    procesos.secundario = True
    import main

    with conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        cur.execute("CREATE TABLE pacientes_demo(id INT PRIMARY KEY, telefono VARCHAR(32),"
                    "estado VARCHAR(20) DEFAULT 'pendiente', whatsapp_opt_out INT DEFAULT 0, respuesta VARCHAR(20))")
        cur.execute("CREATE TABLE envios_programados(id INT PRIMARY KEY, estado VARCHAR(20),"
                    "programado_para DATETIME, wa_phone_id VARCHAR(30))")
        cur.execute("CREATE TABLE programado_destinatarios(prog_id INT, telefono VARCHAR(32),"
                    "KEY(prog_id),KEY(telefono,prog_id))")
        cur.execute("CREATE TABLE log_envios(numero_telefono VARCHAR(32) COLLATE utf8mb4_general_ci,"
                    "estado_envio VARCHAR(12), centro_codigo VARCHAR(12), envio_id INT, plantilla_clave VARCHAR(40),"
                    "whatsapp_message_id VARCHAR(32),estado_whatsapp VARCHAR(20),wa_phone_id VARCHAR(30),"
                    "fecha_hora DATETIME, KEY(numero_telefono,estado_envio,centro_codigo,envio_id),KEY(fecha_hora))")
        cur.execute("INSERT INTO envios_programados VALUES (1,'aprobado','2026-10-01','demo'),"
                    "(2,'cancelado','2026-10-01','demo')")
        cur.execute("CREATE TABLE digito(n INT PRIMARY KEY)")
        cur.execute("INSERT INTO digito VALUES (0),(1),(2),(3),(4),(5),(6),(7),(8),(9)")
        cur.execute("INSERT INTO pacientes_demo(id,telefono) SELECT i, CONCAT('+569',LPAD(i,8,'0')) FROM "
                    "(SELECT a.n+10*b.n+100*c.n+1000*d.n+10000*e.n+1 i FROM digito a,digito b,"
                    "digito c,digito d,digito e WHERE e.n<5) numeros")
        cur.execute("INSERT INTO log_envios SELECT telefono,'enviado','DEMO',1,'anterior',id,'read','demo',"
                    "'2026-10-01' FROM pacientes_demo WHERE id<=20000")
        cur.execute("INSERT INTO programado_destinatarios SELECT 1,telefono FROM pacientes_demo WHERE id BETWEEN 19001 AND 24000")
        cur.execute("INSERT INTO programado_destinatarios SELECT 2,telefono FROM pacientes_demo WHERE id>24000")
        cur.execute("INSERT INTO programado_destinatarios SELECT 1,telefono FROM pacientes_demo WHERE id=22000")
        cur.execute("UPDATE pacientes_demo SET whatsapp_opt_out=1 WHERE id=25000")
        cur.execute("UPDATE pacientes_demo SET estado='error' WHERE id=25001")
        cur.execute("UPDATE pacientes_demo SET respuesta='baja' WHERE id=25002")
        cur.execute("UPDATE pacientes_demo SET estado='enviado' WHERE id<=20000")

    def limitado(*args):
        conn = conectar(*args)
        with conn.cursor() as cur:
            cur.execute("SET SESSION max_statement_time=5")
        return conn

    main.conectar = limitado
    emisor = dict(codigo="DEMO", phoneNumberId="demo")
    for clave, esperado in [(None,(50000,29997,4000)),("nueva",(50000,49997,5000)),("anterior",(50000,29997,4000))]:
        inicio = time.perf_counter()
        resultado = main._contar_elegibles_tabla("pacientes_demo","produccion","produccion",
                                                 emisor=emisor, clave_unica=clave)
        print(clave, resultado, round(time.perf_counter()-inicio,3), flush=True)
        assert resultado == esperado
    with conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        cur.execute("INSERT INTO log_envios (numero_telefono,estado_envio,wa_phone_id,fecha_hora) VALUES "
                    "('+56900020001','enviado','otro','2026-10-01'),"
                    "('+56900020002','enviado','demo','2026-10-02')")
    inicio = time.perf_counter()
    cupo = main._limite_mensajeria_fecha(datetime.date(2026,10,1), "demo")
    print("Cupo diario", cupo, round(time.perf_counter()-inicio,3))
    assert (cupo["enviados_dia"],cupo["reservados_dia"]) == (20000,4000)
    with conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        for i, variante in enumerate(("56900020001", "900020002", "5600020003", "00020004"), 1):
            cur.execute("UPDATE programado_destinatarios SET telefono=%s WHERE prog_id=1 AND telefono=%s",
                        (variante, f"+5690002000{i}"))
            assert cur.rowcount == 1
    assert main._contar_elegibles_tabla("pacientes_demo", "produccion", "produccion",
                                        emisor=emisor) == (50000, 29997, 4000)


if __name__ == "__main__":
    with temporal(Path(sys.argv[1])) as conexion:
        probar(conexion)
