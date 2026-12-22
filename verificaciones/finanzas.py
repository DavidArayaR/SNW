"""Prueba aislada con MariaDB efímera. Nunca usa la configuración de conexión de SNW."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pymysql
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from snw.reportes import clinimetrics as cm
from routes import clinimetrics as rutas
from fastapi import FastAPI
from fastapi.testclient import TestClient


class Contrato(unittest.TestCase):
    def test_http(self):
        with patch.object(cm.api,"Conexion") as cliente:
            r = cliente.return_value.getresponse.return_value
            def enviar():
                return cm.api.peticion("https://finanzas.example","{}", "ficticio")
            for codigo in (401,403,409,422,429,500,503,302):
                r.status=codigo
                self.assertEqual(enviar()[0],"reintento" if codigo in (429,500,503) else "error")
            r.status=200
            for estado in ("estimated","duplicate"):
                r.read.return_value=json.dumps({"data":{"status":estado,"id":3},"error":None})
                self.assertEqual(enviar(),("sincronizado",None,"3"))
            for razon in ("PERIOD_CLOSED","UNMAPPED","REVIEW_REQUIRED","CATALOG","STALE_SOURCE"):
                r.read.return_value=json.dumps({"data":{"status":"pending","reason":razon}})
                self.assertEqual(enviar(),("revision",razon,None))
            self.assertTrue(cm.api.peticion("https://finanzas.example"))
            self.assertNotIn("Authorization",cliente.return_value.request.call_args.args[3])
        for url in ("http://finanzas.example","https://user@host.cl","https://host.cl/?x","https://host.cl:444"):
            with self.assertRaises(ValueError):
                cm.api.validar_url(url)
        with self.assertRaises(ValueError):
            cm.api._direccion("127.0.0.1")


class Integracion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base=Path(tmp.name)/"datos"
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            port=s.getsockname()[1]
        clave=secrets.token_hex(16)
        binario=Path(BINARIO)
        windows=os.name=="nt"
        init=[binario/"mysql_install_db.exe","--password="+clave] if windows else [
            binario/"mariadb-install-db","--no-defaults","--auth-root-authentication-method=normal"]
        subprocess.run([*init,"--datadir="+str(base)],check=True,stdout=subprocess.DEVNULL)
        proc=subprocess.Popen([binario/("mysqld.exe" if windows else "mariadbd"),"--no-defaults",
            "--datadir="+str(base),"--port="+str(port),"--bind-address=127.0.0.1",
            "--socket="+tmp.name+"/db.sock","--pid-file="+tmp.name+"/db.pid","--innodb-buffer-pool-size=32M"],
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),stdout=subprocess.DEVNULL)
        def apagar():
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)
        cls.addClassCleanup(apagar)
        def conectar(database="ficticia"):
            return pymysql.connect(host="127.0.0.1",port=port,user="root",password=clave if windows else "",
                                   database=database,cursorclass=pymysql.cursors.DictCursor)
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("No arrancó la instancia temporal")
            try:
                con=conectar(None)
                break
            except pymysql.OperationalError as exc:
                if _==12 or exc.args[0]!=2003:
                    raise
                time.sleep(.1)
        else:
            raise RuntimeError("Sin conexión a la instancia temporal")
        with con,con.cursor() as c:
            c.execute("CREATE DATABASE ficticia")
        cls.con=staticmethod(conectar)
        for mod in (cm,rutas):
            cls.enterClassContext(patch.object(mod,"conectar",conectar))
        cls.enterClassContext(patch.object(rutas,"auditoria_registrar"))
        cls.enterClassContext(patch.object(rutas,"catalogo_centros",return_value=dict(SMPT="A",MS="B",VS="C")))
        cls.enterClassContext(patch.object(cm.api,"cifrador",return_value=Fernet(Fernet.generate_key())))
        with conectar() as con,con.cursor() as c:
            c.execute("CREATE TABLE configuracion(clave VARCHAR(80) PRIMARY KEY,valor TEXT)")
            c.execute("CREATE TABLE envios(id INT PRIMARY KEY,centro_codigo VARCHAR(10),base_datos VARCHAR(60))")
            c.execute("INSERT INTO envios VALUES(1,'SMPT','produccion'),(2,'MS','pacientes_dev'),(3,'MVYS','reagendar')")
            c.execute("CREATE TABLE paciente_reagendar(log_envio_id INT PRIMARY KEY,modo_prueba INT)")
            c.execute("""CREATE TABLE log_envios(id INT AUTO_INCREMENT PRIMARY KEY,envio_id INT DEFAULT 1,
              wa_phone_id VARCHAR(20) DEFAULT 'emisor',whatsapp_message_id VARCHAR(80),plantilla_clave VARCHAR(30) DEFAULT 'demo',
              precio_categoria VARCHAR(20) DEFAULT 'marketing',precio_unitario DECIMAL(18,8) DEFAULT 35.50,
              precio_moneda VARCHAR(5) DEFAULT 'CLP',precio_tarifa_fecha DATE,cm_precio VARCHAR(12),cm_categoria VARCHAR(32),
              centro_codigo VARCHAR(10),estado_envio VARCHAR(12) DEFAULT 'enviado',estado_whatsapp VARCHAR(12) DEFAULT 'delivered',
              cm_fecha DATETIME,entregado_en DATETIME,fecha_hora DATETIME DEFAULT '2026-10-02 23:00:00',
              numero_telefono VARCHAR(25) DEFAULT '56911111111',tabla_pacientes VARCHAR(64),cm_prueba INT DEFAULT 0,
              cm_modificado TIMESTAMP(6) DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6))""")
        cm.preparar()
        app=FastAPI()
        app.include_router(rutas.registrar(lambda:dict(usuario="demo")))
        cls.client=TestClient(app,base_url="http://testserver/api/clinimetrics/")

    def sql(self,q):
        with self.con() as con,con.cursor() as c:
            c.execute(q)
            filas=c.fetchall()
            con.commit()
            return filas

    def setUp(self):
        for tabla in ("cm_tareas","cm_mensajes","cm_grupos","cm_cola","log_envios","configuracion"):
            self.sql("TRUNCATE "+tabla)
        self.sql("UPDATE cm_control SET marca=NULL,proxima=NULL")
        self.http=self.enterContext(patch.object(cm.api,"peticion",return_value=("sincronizado",None,"1")))
        self.snw=SimpleNamespace(_categorias_por_clave=lambda:{"auto":"service"},_moneda_cuenta=lambda:"CLP",
            _tarifas_guardadas=lambda *a,**k:[],_numeros_prueba_editables=lambda a:set())
        self.assertFalse(cm.paso(self.snw))
        self.cfg=dict(cm.BASE,activo=True,url="https://finanzas.example",desde="2026-10-01",cambio="900.1")
        r=self.client.put("config",json=dict(self.cfg,token=secrets.token_hex(32)))
        self.assertEqual(r.status_code,200,r.text)
        self.assertNotIn("token",self.client.get("config").json())

    def procesar(self):
        for _ in range(100):
            if not cm.paso(self.snw):
                return
        self.fail("La cola no terminó")

    def historico(self):
        self.assertEqual(self.client.post("sincronizar",json={"tipo":"historico"}).status_code,202)
        self.procesar()

    def test_volumen(self):
        with self.con() as con,con.cursor() as cur:
            cur.executemany("INSERT INTO log_envios(whatsapp_message_id) VALUES (%s)",[("privado"+str(i),) for i in range(10000)])
            con.commit()
            cur.execute("SELECT GET_LOCK(CONCAT('cm:',MD5(DATABASE())),0)")
            self.assertFalse(cm.paso(self.snw))
        t=time.monotonic()
        self.procesar()
        print("10000 mensajes, segundos:",round(time.monotonic()-t,2))
        dato=json.loads(self.http.call_args.args[1])
        self.assertEqual(dato,dict(clinic="1",reference=dato["reference"],revision=1,messages=10000,
            effective_date="2026-10-02",currency="CLP",unit_cost="35.5",estimate="355000",cut_amount="0",payable="355000"))
        self.assertNotRegex(str(dato),"privado|56911111111|emisor")
        self.sql("UPDATE log_envios SET estado_whatsapp='read' WHERE id=1")
        self.historico()
        self.http.assert_called_once()
        self.sql("INSERT INTO log_envios(whatsapp_message_id) VALUES ('nuevo')")
        self.historico()
        nuevo=json.loads(self.http.call_args.args[1])
        self.assertEqual((nuevo["revision"],nuevo["messages"],nuevo["reference"]),(2,10001,dato["reference"]))
        self.assertEqual(self.client.get("estado").json()["resumen"]["mensajes"],10001)
        self.assertEqual(len(self.client.get("grupos/"+dato["reference"]).json()["historial"]),2)

    def test_filtros(self):
        self.sql("""INSERT INTO log_envios(whatsapp_message_id,envio_id,estado_whatsapp,cm_precio) VALUES
           ('fallo',1,'failed',NULL),(NULL,1,'read',NULL),('dev',2,'read',NULL),('gratis',1,'read','gratis'),
           ('tarde',1,'sent',NULL),('cita',3,'read',NULL)""")
        self.sql("""INSERT INTO log_envios(whatsapp_message_id,centro_codigo,precio_moneda,precio_unitario) VALUES
            ('a','MS','USD',0.001),('b','MS','USD',0.001),('c','MS','USD',0.001),('d','MS','CLP',12),
            ('e','MS','CLP',12),('f','SMPT','CLP',12),('g','NUEVA','CLP',12),('h','MS','CLP',NULL)""")
        self.sql("UPDATE log_envios SET cm_fecha='2026-10-03' WHERE whatsapp_message_id='e'")
        self.procesar()
        datos=[json.loads(c.args[1]) for c in self.http.call_args_list]
        self.assertEqual(len(datos),5)
        self.assertEqual({d["clinic"] for d in datos},{"1","2","3"})
        self.assertIn(("0.9001","3"),[(d["unit_cost"],d["estimate"]) for d in datos])
        self.assertEqual(self.sql("SELECT error FROM cm_grupos WHERE estado='revision'"),[dict(error="UNMAPPED")])
        self.assertEqual({m["motivo"] for m in self.client.get("estado").json()["motivos"]},{"GRATIS","TARIFA"})
        self.sql("UPDATE log_envios SET estado_whatsapp='delivered' WHERE whatsapp_message_id='tarde'")
        self.sql("UPDATE cm_control SET proxima=NULL")
        self.procesar()
        self.assertEqual(self.http.call_count,6)

    def test_servicio(self):
        self.sql("""INSERT INTO log_envios(whatsapp_message_id,envio_id,plantilla_clave,precio_categoria,cm_precio)
            VALUES ('auto1',NULL,'auto','service','regular'),('auto2',NULL,'auto','service','gratis'),
                   ('auto3',NULL,'auto','service','regular')""")
        self.sql("UPDATE log_envios SET centro_codigo='MS',cm_prueba=(id=3)")
        self.procesar()
        self.http.assert_called_once()
        dato=json.loads(self.http.call_args.args[1])
        self.assertEqual((dato["estimate"],dato["messages"]),("36",1))
        self.assertEqual(cm.costos.indicacion_meta({"type":"free_customer_service","category":"utility"}),
                         ("gratis","utility"))

    def test_credencial(self):
        self.sql("INSERT INTO log_envios(whatsapp_message_id) VALUES ('demo')")
        self.http.return_value=("error","HTTP 401",None)
        self.procesar()
        self.historico()
        self.http.assert_called_once()
        self.assertEqual(self.client.get("estado").json()["resumen"]["errores"],1)
        self.http.return_value=("sincronizado",None,"2")
        self.assertTrue(self.client.post("reintentar").json()["actualizado"])
        self.procesar()
        self.assertEqual(self.http.call_args_list[0],self.http.call_args_list[1])
        self.assertEqual(self.client.put("config",json=dict(self.cfg,url="https://otro.example")).status_code,422)

    def test_reinicio(self):
        self.sql("INSERT INTO log_envios(whatsapp_message_id) VALUES ('demo')")
        def interrumpir(*args):
            # Segunda conexión durante la espera HTTP, tras confirmar el estado procesando.
            self.assertFalse(cm.paso(self.snw))
            raise TimeoutError()
        self.http.side_effect=interrumpir
        self.procesar()
        self.assertEqual(self.sql("SELECT estado FROM cm_cola")[0]["estado"],"reintento")
        self.sql("UPDATE cm_cola SET proximo=NULL,estado='procesando'")
        self.http.side_effect=None
        cm.preparar()
        self.procesar()
        self.assertEqual(self.http.call_args_list[0],self.http.call_args_list[1])
        self.assertEqual(self.sql("SELECT estado FROM cm_cola")[0]["estado"],"sincronizado")
        self.sql("UPDATE log_envios SET estado_whatsapp='failed'")
        self.historico()
        self.assertEqual(self.sql("SELECT error FROM cm_grupos")[0]["error"],"TOTAL_CERO")


if __name__=="__main__":
    BINARIO=sys.argv.pop(1) if len(sys.argv)>1 else "D:/XAMPP/mysql/bin"
    unittest.main()
