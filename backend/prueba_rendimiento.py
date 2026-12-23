"""Prueba aislada de cola y despacho. Uso: python backend/prueba_rendimiento.py D:/XAMPP/mysql/bin"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from unittest.mock import patch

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


def probar_freno():
    from collections import namedtuple
    from snw import rendimiento
    Cpu = namedtuple("Cpu", "user idle")
    freno = rendimiento.FrenoMasivo()
    with patch.object(rendimiento, "psutil") as monitor, patch.object(
            rendimiento.time, "monotonic") as reloj, patch.object(
            rendimiento, "_registrar_saturacion") as registro:
        monitor.cpu_times.side_effect = [Cpu(0, 0), Cpu(95, 5), Cpu(190, 10),
                                         Cpu(270, 30), Cpu(310, 90)]
        for instante in (0, 2, 4):
            reloj.return_value = instante
            assert freno.espera() == 0
        assert freno.espera() == 1
        reloj.return_value = 4.5
        assert freno.espera() == .5
        reloj.return_value = 6
        assert freno.espera() == 0 and freno.espera() == 1
        reloj.return_value = 8
        assert freno.espera() == 0 and freno.espera() == 0
        registro.assert_called_once()


def probar_ritmo_masivo():
    """Meta lenta simulada. La reserva por emisor sí pasa por MariaDB."""
    from main import _trabajadores_envio
    from snw.whatsapp import wa_dispatch_limit as limite, whatsapp_service as wa
    inicios = []
    reglas = dict(mps=2, mps_inicial=2, pair_seconds=6)

    def peticion(*args, **kwargs):
        inicios.append(time.monotonic())
        time.sleep(1.15)
        return SimpleNamespace(status_code=200)

    def enviar(i):
        api = wa.WhatsAppApiClient("ficticio", "ritmo", SimpleNamespace(request=peticion))
        api._peticion_masiva("POST", "simulado", {"to": f"569{i:08d}"}, None)

    with (patch.object(limite, "politica", return_value=reglas),
          patch.object(wa, "politica_despacho", return_value=reglas),
          patch.object(wa, "reservar_despacho", wraps=limite.reservar) as reservas):
        with ThreadPoolExecutor(max_workers=_trabajadores_envio(reglas["mps"])) as pool:
            list(pool.map(enviar, range(12)))
    assert len(inicios) == 12
    assert all(b - a >= 1 for a, b in zip(inicios, inicios[2:])), inicios
    ritmo = (len(inicios) - 1) / (inicios[-1] - inicios[0])
    print(f"Ritmo con 1,15 s de latencia: {ritmo:.3f}/s, {reservas.call_count} intentos de reserva para 12 salidas")
    assert 1.8 <= ritmo <= 2.001, ritmo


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
    habilitado = main._paciente_habilitado_antes_de_enviar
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
                  "centro_codigo numero_emisor cm_prueba cm_precio cm_categoria cm_fecha").split()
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
        probar_ritmo_masivo()
        from snw.whatsapp.whatsapp_service import WhatsAppService
        cur.execute("ALTER TABLE log_envios ADD id BIGINT AUTO_INCREMENT PRIMARY KEY, ADD entregado_en DATETIME")
        cur.execute("ALTER TABLE envios ADD tabla_pacientes TEXT, ADD base_datos TEXT")
        cur.execute("ALTER TABLE pacientes_dev ADD whatsapp_opt_out INT DEFAULT 0")
        cur.execute("CREATE TABLE whatsapp_eventos (clave CHAR(64) PRIMARY KEY, payload TEXT)")
        servicio = WhatsAppService()
        evento = {"entry": [{"id": "demo"}]}
        assert not servicio._evento_duplicado(evento)
        servicio._guardar_evento(evento)
        assert servicio._evento_duplicado(evento)
        mid = "demo" + filas[0]["telefono"]
        cur.execute("UPDATE log_envios SET tabla_pacientes='pacientes_dev' WHERE whatsapp_message_id=%s", (mid,))
        for estado, wa, esperado in (
            ("sent", "sent", "enviado"), ("failed", "failed", "error"),
            ("sent", "failed", "error"), ("delivered", "delivered", "enviado"),
            ("read", "read", "enviado"), ("failed", "read", "enviado"),
            ("delivered", "read", "enviado"),
        ):
            servicio._actualizar_estado(mid, estado, "simulado")
            cur.execute("SELECT estado_whatsapp,estado_envio FROM log_envios WHERE whatsapp_message_id=%s", (mid,))
            fila = cur.fetchone()
            assert fila and (fila["estado_whatsapp"], fila["estado_envio"]) == (wa, esperado), (estado, fila)
            cur.execute("SELECT estado FROM pacientes_dev WHERE id=1")
            assert cur.fetchone()["estado"] == esperado, estado
        # Reproducir una instalación con colación distinta de unicode_ci.
        cur.execute("ALTER TABLE log_envios MODIFY numero_telefono VARCHAR(32) COLLATE utf8mb4_general_ci,"
                    " ADD INDEX idx_numero(numero_telefono)")
        cur.execute("CREATE TABLE programado_destinatarios (prog_id INT, telefono VARCHAR(32)"
                    " COLLATE utf8mb4_general_ci, INDEX idx_numero(telefono))")
        cur.execute("INSERT INTO envios_programados(id,estado) VALUES (3,'pendiente')")
        cur.executemany("INSERT INTO programado_destinatarios VALUES (3,%s)",
                        [(d["telefono"],) for d in filas[200:1200]])
        emisor = dict(codigo="DEMO", phoneNumberId="demo")
        def permite(n):
            return habilitado(n, filas[n-1]["telefono"], "produccion", "pacientes_dev", emisor)
        assert permite(150) and not permite(201) and not permite(1)
        for tabla, condicion in [
            ("log_envios", main._condicion_sin_envio_anterior("%(telefono_destino)s")),
            ("programado_destinatarios", main.reservas_programadas.existe_reserva_sql(
                "%(telefono_destino)s", parametro=True)),
        ]:
            cur.execute("EXPLAIN SELECT " + condicion, dict(main._parametros_envio_anterior(emisor),
                                                            telefono_destino=filas[0]["telefono"]))
            plan = cur.fetchall()
            assert any(p["key"] == "idx_numero" and p["type"] in ("ref", "range", "const")
                       for p in plan), (tabla, plan)
        # Ficha pendiente de otra base, con un envío de la misma clínica.
        cur.execute("CREATE TABLE pacientes_promo LIKE pacientes_dev")
        cur.execute("INSERT INTO pacientes_promo(id, telefono) SELECT id, telefono FROM pacientes_dev "
                    "WHERE id IN (1, 150, 201)")
        def contar(clave):
            return main._contar_elegibles_tabla("pacientes_promo", "produccion", "produccion",
                                                emisor=emisor, clave_unica=clave)
        def verificar(clave):
            return habilitado(1, filas[0]["telefono"], "produccion", "pacientes_promo",
                              emisor, clave_unica=clave)
        def reservar(incluir=False, clave="promo"):
            body = main.ProgCrearIn(plantilla_id=1, limite=2, programado_para="2030-01-01T10:00",
                                    incluir_otras_plantillas=incluir)
            seleccion = main._clave_unica_envio(body, {"clave": clave}, "produccion")
            return [r["id"] for r in main._preelegir_pacientes_prog(
                "pacientes_promo", "produccion", "produccion", 3, cur=cur,
                emisor=emisor, clave_unica=seleccion)]
        def revalidar():
            vivos, _ = main._revivir_destinatarios_prog(
                "pacientes_promo", "produccion", "produccion", [1, 150], emisor=emisor, clave_unica="promo")
            return [r["id"] for r in vivos]
        assert reservar() == reservar(True, "demo") == [150]
        assert reservar(True) == [1, 150]  # 201 tiene otra reserva activa.
        assert contar(None) == contar("demo") == (3, 2, 1)
        assert contar("promo") == (3, 3, 1)
        assert not verificar(None) and not verificar("demo") and verificar("promo")
        cur.execute("UPDATE pacientes_promo SET whatsapp_opt_out=1 WHERE id=1")
        assert reservar(True) == revalidar() == [150]
        assert not verificar("promo") and contar("promo") == (3, 2, 1)
        cur.execute("UPDATE pacientes_promo SET whatsapp_opt_out=0, estado='enviado' WHERE id=1")
        assert reservar(True) == revalidar() == [1, 150]
        assert verificar("promo") and contar("promo") == (3, 3, 1)
        assert not verificar(None) and not verificar("demo") and contar("demo") == (3, 2, 1)
        cur.execute("UPDATE pacientes_promo SET estado='error' WHERE id=1")
        assert reservar(True) == revalidar() == [150]
        assert not verificar("promo") and contar("promo") == (3, 2, 1)
        cur.execute("UPDATE pacientes_promo SET estado='enviado' WHERE id=1")
        cur.execute("UPDATE log_envios SET plantilla_clave='promo' WHERE whatsapp_message_id=%s", (mid,))
        assert reservar(True) == revalidar() == [150]
        assert not verificar("promo") and contar("promo") == (3, 2, 1)
        print("OK pendientes y enviados con otras plantillas, reservas, bajas y control del último momento")
        print("OK búsqueda por índice en historial y reservas")
        print("OK deduplicación y estados de entrega fuera de orden")
        print("OK pausa, cancelación, programado, rechazo, reinicio y resultado incierto")


if __name__ == "__main__":
    probar_freno()
    with temporal(Path(sys.argv[1])) as conexion:
        probar(conexion)
