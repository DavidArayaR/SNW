"""Medición reproducible con MariaDB temporal de XAMPP, sin envíos ni datos reales."""
from pathlib import Path
import sys
import time
import datetime
from unittest.mock import patch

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
                    "fecha_hora DATETIME, KEY(numero_telefono,estado_envio,centro_codigo,envio_id),"
                    "KEY idx_log_cupo_emisor_fecha(wa_phone_id,estado_envio,fecha_hora))")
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
    with conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        cur.execute("ALTER TABLE pacientes_demo ADD nombre VARCHAR(100), ADD apellido VARCHAR(100)")
        cur.execute("ALTER TABLE programado_destinatarios ADD paciente_id INT, ADD nombre VARCHAR(150)")
        cur.execute("ALTER TABLE envios_programados MODIFY id INT AUTO_INCREMENT, ADD area_id INT,"
                    " ADD reservo_lista_id INT, ADD tabla TEXT, ADD ambiente TEXT, ADD plantilla_id INT,"
                    " ADD plantilla_nombre TEXT, ADD limite INT, ADD creador VARCHAR(50), ADD creador_nombre TEXT,"
                    " ADD decidido_por TEXT, ADD token TEXT, ADD centro_codigo TEXT, ADD numero_emisor TEXT,"
                    " ADD incluir_otras_plantillas INT")
    futuro = max(datetime.date.today() + datetime.timedelta(days=2), datetime.date(2027, 1, 1)).isoformat()
    sesion = dict(rol="admin", usuario="demo")
    datos = dict(centro="DEMO", plantilla_id=1, programado_para=futuro+"T10:00", ambiente="produccion")
    plantilla = dict(id=1, clave="demo", centro_codigo="DEMO", whatsapp_template_status="APPROVED")
    emisor["phoneNumber"] = "demo"
    config = dict(entorno="produccion", metodo_envio="api_oficial", wa_messaging_limit_24h="100000")
    with patch.multiple(main, config_get=config.get, leer_plantillas=lambda: [plantilla],
                        _exigir_centro_envio=lambda codigo: emisor, catalogo_centros=lambda: ["DEMO"],
                        resolver_centro=lambda codigo: emisor, nombre_base=lambda amb: "pacientes_demo",
                        tabla_pacientes=lambda amb: "pacientes_demo", tiene_permiso=lambda *args: True,
                        _envio_requiere_confirmacion=lambda *args: False):
        inicio = time.perf_counter()
        vista = main.contar_destinatarios(main.DestinosIn(**datos, fecha=futuro, prevision_programado=True), sesion)
        assert vista["libres"] == 25997
        print("Vista programado", round(time.perf_counter()-inicio, 3), flush=True)
        inicio = time.perf_counter()
        resultado = main.crear_programado(main.ProgCrearIn(**datos, limite=4437), sesion)
        print("Guardar 4437", round(time.perf_counter()-inicio, 3), flush=True)
        assert resultado["preelegidos"] == 4437
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(DISTINCT paciente_id) n, MIN(paciente_id) primero,"
                        " MAX(paciente_id) ultimo FROM programado_destinatarios WHERE prog_id=%s", (resultado["id"],))
            assert cur.fetchone() == dict(n=4437, primero=24001, ultimo=28440)
        actual = main.contar_destinatarios(main.DestinosIn(**datos, fecha=futuro, prevision_programado=True), sesion)
        assert actual["libres"] == vista["libres"] - 4437
        assert actual["limite_mensajeria"]["reservados_dia"] == 4437
        for limite, cuota, estado in [(1, "4437", 429), (actual["libres"]+1, "100000", 422)]:
            config["wa_messaging_limit_24h"] = cuota
            try:
                main.crear_programado(main.ProgCrearIn(**datos, limite=limite), sesion)
            except main.HTTPException as exc:
                assert exc.status_code == estado
            else:
                raise AssertionError("Se aceptó una reserva sin cupo suficiente")
        with conectar() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) n FROM envios_programados WHERE creador='demo'")
            assert cur.fetchone()["n"] == 1


if __name__ == "__main__":
    with temporal(Path(sys.argv[1])) as conexion:
        probar(conexion)
