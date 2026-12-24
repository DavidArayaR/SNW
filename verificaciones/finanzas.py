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
from datetime import date, datetime
from decimal import Decimal
import httpx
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


class Graph(unittest.TestCase):
    def setUp(self):
        self.dia=date(2025,5,1)
        self.numero="56900000000"
        self.enterContext(patch.object(cm.pricing_meta,"config_all",return_value={
            "SMPT_WSP_PHONE_NUMBER":"+"+self.numero,"SMPT_WSP_PHONE_NUMBER_ID":"123456",
            "SMPT_WSP_WABA_ID":"654321","SMPT_WSP_ACCESS_TOKEN":"ficticio","wa_graph_version":"v26.0"}))
        self.get=self.enterContext(patch.object(httpx.Client,"get"))
        self.inicio=int(datetime(2025,5,1,tzinfo=cm.ZONA).timestamp())
        self.punto=dict(start=self.inicio,phone_number=self.numero,volume=3,cost=2.31)
        self.cuenta=httpx.Response(200,json={"currency":"CLP"})

    def test_paginas(self):
        self.get.side_effect=[self.cuenta,httpx.Response(200,json={"data":[{"data_points":[self.punto]}],
            "paging":{"next":"https://otro.example","cursors":{"after":"cursor"}}}),
            httpx.Response(200,json={"data":[{"data_points":[self.punto,dict(self.punto,start=self.inicio+1800)]}]})]
        self.assertEqual(cm.pricing_meta.consultar("SMPT",self.dia,self.dia),
                         (self.numero,"CLP",{self.dia:(6,Decimal("4.62"))}))
        self.assertEqual(self.get.call_args.args[0],"654321/pricing_analytics")
        params=self.get.call_args.kwargs["params"]
        self.assertEqual(json.loads(params["phone_numbers"]),[self.numero])
        self.assertEqual(params["after"],"cursor")
        self.assertEqual(params["start"],self.inicio)

    def test_emisor_y_errores(self):
        for respuesta in (httpx.Response(403,json={"error":{"code":200,"message":"privado"}}),
                          httpx.Response(200,json={"data":[{"data_points":[dict(self.punto,phone_number="otro")]}]}),
                          httpx.Response(200,json={"data":[{"data_points":[dict(self.punto,cost=-1)]}]})):
            self.get.side_effect=[self.cuenta,respuesta]
            with self.assertRaises(cm.pricing_meta.ErrorMeta) as error:
                cm.pricing_meta.consultar("SMPT",self.dia,self.dia)
            self.assertNotIn("privado",str(error.exception))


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
        for tabla in ("cm_meta_tareas","cm_tareas","cm_mensajes","cm_grupos","cm_cola","log_envios","configuracion"):
            self.sql("TRUNCATE "+tabla)
        self.sql("UPDATE cm_control SET marca=NULL,proxima=NULL,error=NULL")
        self.http=self.enterContext(patch.object(cm.api,"peticion",return_value=("sincronizado",None,"1")))
        self.snw=None
        self.dia=date(2026,10,2)
        self.enterContext(patch.object(cm,"hoy",return_value=self.dia))
        self.meta=self.enterContext(patch.object(cm.pricing_meta,"consultar",
            return_value=("56900000000","CLP",{self.dia:(10000,Decimal("355000"))})))
        self.assertFalse(cm.paso(self.snw))
        self.cfg=dict(cm.BASE,clinicas={"SMPT":"1"},activo=True,url="https://finanzas.example",desde="2026-10-01",cambio="900.1")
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
        # Sin mensajes locales: incluye gastos externos y pruebas.
        self.procesar()
        dato=json.loads(self.http.call_args.args[1])
        self.assertEqual(dato,dict(clinic="1",reference=dato["reference"],revision=1,messages=10000,
            effective_date="2026-10-02",currency="CLP",unit_cost="35.5",estimate="355000",cut_amount="0",payable="355000"))
        self.assertNotIn("56900000000",str(dato))
        self.historico()
        self.http.assert_called_once()
        self.meta.return_value=("56900000000","CLP",{self.dia:(10000,Decimal("355080"))})
        self.historico()
        nuevo=json.loads(self.http.call_args.args[1])
        self.assertEqual((nuevo["revision"],nuevo["estimate"],nuevo["reference"]),(2,"355080",dato["reference"]))
        self.assertEqual(self.client.get("estado").json()["resumen"]["mensajes"],10000)
        self.assertEqual(len(self.client.get("grupos/"+dato["reference"]).json()["historial"]),2)

    def test_conversion(self):
        self.meta.return_value=("56900000000","USD",{self.dia:(3,Decimal("0.003"))})
        self.procesar()
        dato=json.loads(self.http.call_args.args[1])
        self.assertEqual((dato["estimate"],dato["unit_cost"]),("3","0.9001"))

    def test_clinicas_y_tramos(self):
        cfg = dict(self.cfg, clinicas={"SMPT":"1","MS":"3"},desde="2026-09-23")
        self.assertEqual(self.client.put("config",json=cfg).status_code,200)
        def consultar(centro, desde, hasta):
            self.assertLess((hasta-desde).days,7)
            if centro=="SMPT":
                raise cm.pricing_meta.ErrorMeta("Meta HTTP 403")
            return "56900000001","CLP",{desde:(3,Decimal("100.50"))}
        self.meta.side_effect=consultar
        self.procesar()
        self.assertEqual(self.http.call_count,2)
        for llamada in self.http.call_args_list:
            dato=json.loads(llamada.args[1])
            self.assertEqual((dato["clinic"],dato["estimate"]),("3","101"))
        self.assertEqual(self.client.post("sincronizar",json={"tipo":"historico","desde":"2020-01-01"}).status_code,422)

    def test_legado(self):
        self.sql("INSERT INTO cm_grupos(referencia,centro,fecha,origen,revision,aceptados,estado)"
                 " VALUES ('antiguo','SMPT','2026-10-02','123',1,5,'sincronizado')")
        self.procesar()
        self.http.assert_not_called()
        self.assertEqual(self.sql("SELECT error FROM cm_grupos WHERE origen='Meta'"),[dict(error="HISTORICO_LOCAL")])

    def test_sin_datos(self):
        self.meta.return_value=("56900000000","CLP",{})
        self.procesar()
        self.http.assert_not_called()
        self.meta.side_effect=cm.pricing_meta.ErrorMeta("Meta HTTP 403")
        self.historico()
        self.http.assert_not_called()
        self.assertIn("403", self.client.get("estado").json()["control"]["error"])
        self.meta.side_effect=None
        self.meta.return_value=("56900000000","CLP",{self.dia:(10,Decimal("9.50"))})
        self.assertTrue(self.client.post("reintentar").json()["actualizado"])
        self.procesar()
        self.assertEqual(json.loads(self.http.call_args.args[1])["estimate"],"10")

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
        self.meta.return_value=("56900000000","CLP",{self.dia:(0,Decimal("0"))})
        self.historico()
        self.assertEqual(self.sql("SELECT error FROM cm_grupos")[0]["error"],"TOTAL_CERO")


if __name__=="__main__":
    BINARIO=sys.argv.pop(1) if len(sys.argv)>1 else "D:/XAMPP/mysql/bin"
    unittest.main()
