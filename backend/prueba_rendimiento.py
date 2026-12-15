"""Prueba aislada de cola y despacho. Uso: python backend/prueba_rendimiento.py D:/XAMPP/mysql/bin"""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import pymysql
import db
from snw.seguridad import supresion
from snw.infraestructura import procesos


@contextmanager
def temporal(binario):
    with tempfile.TemporaryDirectory() as tmp:
        ruta = str(Path(tmp) / "datos")
        clave = secrets.token_hex(16)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            puerto = str(sock.getsockname()[1])
        subprocess.run([binario / "mysql_install_db.exe", "--datadir=" + ruta,
                        "--password=" + clave, "--port=" + puerto], check=True, stdout=subprocess.DEVNULL)
        servidor = subprocess.Popen([binario / "mysqld.exe", "--no-defaults", "--datadir=" + ruta,
                                     "--port=" + puerto, "--bind-address=127.0.0.1", "--console"],
                                    creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL)

        def conectar(entorno=None):
            return pymysql.connect(host="127.0.0.1", port=int(puerto), user="root", password=clave,
                                   cursorclass=db.CursorMedido, database=None if entorno == "inicio" else "prueba")
        try:
            for _ in range(80):
                if servidor.poll() is not None:
                    raise RuntimeError("No arrancó MariaDB temporal")
                try:
                    conn = conectar("inicio")
                    break
                except pymysql.err.OperationalError:
                    time.sleep(.2)
            else:
                raise TimeoutError("MariaDB temporal")
            with conn, conn.cursor() as cur:
                cur.execute("CREATE DATABASE prueba CHARACTER SET utf8mb4")
            yield conectar
        finally:
            if servidor.poll() is None:
                try:
                    with conectar("inicio") as c, c.cursor() as cur:
                        cur.execute("SHUTDOWN")
                    servidor.wait(10)
                finally:
                    if servidor.poll() is None:
                        servidor.terminate()
                        servidor.wait()


def probar(conectar):
    db.conectar = conectar
    cfg = dict(db.CONFIG_DEFAULTS, metodo_envio="api_oficial")
    db._cargar_config = lambda: (cfg, True)
    procesos.secundario = True
    supresion._clave_hmac = lambda: b"prueba"
    import main
    cola = main.cola
    main._ajustar_rendimiento()
    db.log_error = lambda mensaje, *a, **kw: print("Incidencia simulada", mensaje)
    plantilla = dict(id=1, clave="demo", texto="Hola {nombre}", whatsapp_template_status="APPROVED")
    main.leer_plantillas = lambda: [plantilla]
    main._emisor_vigente = lambda em: True
    main.politica_despacho = lambda tel: {"mps": 4}
    main._restriccion_envio_desarrollo = lambda *a: None
    main._paciente_habilitado_antes_de_enviar = lambda *a, **kw: True
    main.esta_suprimido = lambda tel: False
    llamadas = []

    class Canal(main.MotorApiOficial):
        def __init__(self):
            self.servicio = SimpleNamespace(cliente_compartido_envio=lambda **kw: nullcontext())

        def disponible(self):
            return True

        def enviar(self, telefono, mensaje, **kw):
            llamadas.append(telefono)
            return (False, None, "rechazo simulado") if telefono.endswith("2") else (True, "demo"+telefono, None)

    main.obtener_canal = lambda *a: Canal()
    with conectar() as conn, conn.cursor() as cur:
        conn.autocommit(True)
        cola.instalar(cur)
        cur.execute("CREATE TABLE supresion_telefonos (huella CHAR(64) PRIMARY KEY, estado VARCHAR(20))")
        cur.execute("CREATE TABLE pacientes_baja_huellas (huella CHAR(64) PRIMARY KEY, activo INT)")
        cur.execute("CREATE TABLE whatsapp_avisos_unicos (telefono VARCHAR(20), tipo VARCHAR(40))")
        cur.execute("CREATE TABLE snw_migraciones_datos (codigo VARCHAR(128), completada INT)")
        cur.execute("INSERT INTO snw_migraciones_datos VALUES (%s,1)", (supresion.MIGRACION_HUELLAS_BAJA,))
        numero = "+56912345678"
        huella = supresion.huella_telefono(numero)
        assert not supresion.esta_bloqueado_para_envio(numero)
        cur.execute("INSERT INTO pacientes_baja_huellas VALUES (%s,1)", (huella,))
        assert supresion.esta_bloqueado_para_envio(numero)
        assert not supresion.esta_bloqueado_para_envio(numero, permitir_aviso_baja=True)
        cur.execute("INSERT INTO supresion_telefonos VALUES (%s,'pendiente')", (huella,))
        assert supresion.esta_bloqueado_para_envio(numero, permitir_aviso_baja=True)
        assert supresion.esta_suprimido(numero)
        cur.execute("CREATE TABLE pacientes_dev (id INT PRIMARY KEY,nombre TEXT,apellido TEXT,telefono VARCHAR(20),"
                    "estado VARCHAR(20) DEFAULT 'pendiente', interesado INT,no_interesado INT)")
        cur.execute("CREATE TABLE envios (id INT PRIMARY KEY,estado TEXT,enviados INT,fallidos INT)")
        cur.execute("CREATE TABLE envios_programados (id INT PRIMARY KEY,estado TEXT,job_id TEXT,motivo TEXT)")
        campos = ("envio_id paciente_id nombre_paciente numero_telefono mensaje plantilla_clave estado_envio "
                  "descripcion_error whatsapp_message_id estado_whatsapp area_id tabla_pacientes wa_phone_id "
                  "centro_codigo numero_emisor").split()
        cur.execute("CREATE TABLE log_envios (" + ",".join(c+" TEXT" for c in campos) + ")")
        filas = [dict(id=i, telefono=f"+569{i:08d}") for i in range(1, 50001)]
        cur.executemany("INSERT INTO pacientes_dev(id,nombre,apellido,telefono) VALUES (%s,'Test','SNW',%s)",
                        [(d["id"], d["telefono"]) for d in filas])

        def crear(numero, n, programado=None):
            jid = f"{numero:08d}"
            cur.execute("INSERT INTO envios(id) VALUES (%s)", (numero,))
            job = dict(ambiente="desarrollo", base="desarrollo", tabla_area=None, envio_id=numero,
                       total=n, fallidos=0, plantilla=plantilla, destinatarios=filas[:n], programado_id=programado,
                       emisor=dict(codigo="DEMO", phoneNumberId="demo", phoneNumber="demo"))
            job["metodo"] = "api_oficial"
            main.JOBS[jid] = job
            main._encolar_o_iniciar(jid, None)
            assert jid not in main.JOBS and cola.consultar(jid)[jid]["total"] == n
            return jid, job

        for n in (1000, 10000, 50000):
            inicio = time.perf_counter()
            jid, job = crear(n, n)
            cantidad = sum(1 for _ in cola.destinatarios(jid, job, "pacientes_dev", main.renderizar_mensaje, 100))
            assert cantidad == n
            print(f"{n} encolados y leídos en {time.perf_counter()-inicio:.2f} s", flush=True)
            cola.controlar(jid, "cancelar")
            cola.ejecutar(jid, main)
            assert not llamadas and cola.consultar(jid)[jid]["estado"] == "cancelado"
        cur.execute("INSERT INTO envios_programados(id,estado) VALUES (1,'enviando')")
        jid, _ = crear(1, 100, 1)
        cola.controlar(jid, "pausa")
        assert not cola.iniciar(jid, 1)
        cola.controlar(jid, "activo")
        cola.ejecutar(jid, main)
        cola.ejecutar(jid, main)
        fin = cola.consultar(jid)[jid]
        assert (fin["enviados"], fin["fallidos"], len(set(llamadas)), len(llamadas)) == (90, 10, 100, 100), fin
        cur.execute("SELECT COUNT(*) AS n FROM log_envios")
        assert cur.fetchone()["n"] == 100
        cur.execute("SELECT estado FROM envios_programados")
        assert cur.fetchone()["estado"] == "enviado"
        jid, _ = crear(2, 200)
        assert cola.iniciar(jid, 101)
        cola.ejecutar(jid, main)
        assert cola.consultar(jid)[jid]["estado"] == "error" and len(llamadas) == 100
        cur.execute("SELECT estado FROM pacientes_dev WHERE id=101")
        assert cur.fetchone()["estado"] == "error"
        # Reinicio en un límite seguro. Solo se despachan los turnos pendientes.
        jid, _ = crear(3, 10)
        cur.execute("UPDATE snw_despacho_turnos SET estado='enviado' WHERE job_id=%s AND paciente_id<=5", (jid,))
        cola.ejecutar(jid, main)
        assert len(llamadas) == 105 and cola.consultar(jid)[jid]["enviados"] == 10
        assert not set(llamadas[-5:]).intersection(d["telefono"] for d in filas[:5])
        cola._limpiar()
        from snw.whatsapp.wa_dispatch_limit import _reservar_una_vez
        cur.execute("CREATE TABLE wa_despacho_canales (phone_id VARCHAR(32) PRIMARY KEY, proximo_turno DATETIME(6),"
                    "bloqueado_hasta DATETIME(6), mps_actual INT, prioridad_hasta DATETIME(6), ajustado_en DATETIME(6))")
        cur.execute("CREATE TABLE wa_despacho_pares (phone_id VARCHAR(32), destinatario_hash VARCHAR(64),"
                    "proximo_turno DATETIME(6), PRIMARY KEY(phone_id,destinatario_hash))")
        reglas = dict(mps=2, mps_inicial=2, pair_seconds=6)
        assert _reservar_una_vez("demo", "a", reglas) == 0
        assert _reservar_una_vez("demo", "b", reglas, True) > 0
        cur.execute("UPDATE wa_despacho_canales SET proximo_turno=UTC_TIMESTAMP(6)")
        assert _reservar_una_vez("demo", "c", reglas) > 0
        assert _reservar_una_vez("demo", "b", reglas, True) == 0
        assert _reservar_una_vez("demo", "b", reglas, True) > 4
        print("OK pausa, cancelación, programado, rechazo, reinicio y resultado incierto")


if __name__ == "__main__":
    with temporal(Path(sys.argv[1])) as conexion:
        probar(conexion)
