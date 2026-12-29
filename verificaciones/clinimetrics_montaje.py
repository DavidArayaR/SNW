"""Pruebas ASGI sin acceso a MariaDB, Gmail ni Meta."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import Clinimetrics
from Clinimetrics import configuracion
from Clinimetrics.app import auth
from Clinimetrics.app.database import Settings
from Clinimetrics.app.urls import public_url


class Montaje(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        Clinimetrics.montar(self.app)
        self.app.get("/")(lambda: {"servicio": "snw"})
        self.cfg = Settings(env="test", root_path="/clinimetrics")
        self.config = self.enterContext(patch.object(Clinimetrics, "configuracion", return_value=self.cfg))

    def test_paginas_api_y_recuperacion(self):
        with TestClient(self.app) as client:
            r = client.get("/clinimetrics", follow_redirects=False)
            self.assertEqual((r.status_code, r.headers["location"]), (308, "/clinimetrics/"))
            self.assertIn("/clinimetrics/modules/", client.get("/clinimetrics/").text)
            self.assertIn("/clinimetrics/modules/", client.get("/clinimetrics/access").text)
            self.assertEqual(client.get("/clinimetrics/modules/urls.js").status_code, 200)
            self.assertEqual(client.get("/clinimetrics/api/health").json()["data"]["status"], "ok")
            self.assertEqual(client.get("/api/health").status_code, 404)
            self.assertEqual(public_url(self.cfg, "/access"), "http://127.0.0.1:8000/clinimetrics/access")
            self.assertEqual(client.get("/clinimetrics/app/database.py").status_code, 404)

    def test_cookie_y_websocket(self):
        with TestClient(self.app) as client, patch.object(auth, "connect") as connect, patch.object(
            auth, "matches", return_value=True
        ):
            cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = (1, "hash")
            r = client.post("/clinimetrics/api/login", json={"email":"a@example.org","password":"test"})
            self.assertIn("cf_session=", r.headers["set-cookie"])
            self.assertIn("Path=/clinimetrics/", r.headers["set-cookie"])
            self.assertNotIn("cookie", client.get("/").request.headers)
            with self.assertRaises(WebSocketDisconnect) as exc:
                with client.websocket_connect("/clinimetrics/api/centers/1/events",
                                              headers={"origin": "https://otro.example"}):
                    self.fail("Origen incorrecto aceptado")
            self.assertEqual(exc.exception.code, 1008)
            with patch.object(auth, "identity", return_value=(1, 2)) as identity, patch.object(
                auth, "require", return_value="viewer"
            ), client.websocket_connect("/clinimetrics/api/centers/1/events", headers={
                "origin": self.cfg.public_url, "authorization": "Bearer snw",
                "cookie": "cf_session=abc_1; snw_token=privado",
            }) as ws:
                self.assertEqual(ws.receive_json()["events"], [])
                socket = identity.call_args.args[1]
                self.assertEqual(socket.cookies, {"cf_session": "abc_1"})
                self.assertNotIn("authorization", socket.headers)

    def test_fallo_aislado(self):
        self.config.side_effect = RuntimeError()
        with self.assertLogs("uvicorn.error", "ERROR"), TestClient(self.app) as client:
            self.assertEqual(client.get("/clinimetrics/").status_code, 503)
            self.assertEqual(client.get("/").json()["servicio"], "snw")

    def test_diagnostico_de_inicio_sin_exponer_secretos(self):
        for error, motivo in (
            (Clinimetrics.ZoneInfoNotFoundError("privado"), "tzdata"),
            (Clinimetrics.OperationalError(1045, "privado"), "1045"),
            (ModuleNotFoundError("privado", name="ejemplo"), "ejemplo"),
        ):
            self.config.side_effect = error
            with self.assertLogs("uvicorn.error", "ERROR") as logs, TestClient(self.app) as client:
                respuesta = client.get("/clinimetrics/")
                self.assertEqual(respuesta.status_code, 503)
                self.assertNotIn(motivo, respuesta.text)
            self.assertIn(motivo, logs.output[0])
            self.assertNotIn("privado", str(logs.output))

    def test_rechaza_base_compartida(self):
        with patch.object(Settings, "from_env", return_value=Settings(db_name="snw_base")), patch.dict(
            "os.environ", DB_NOMBRE="snw_base"
        ), self.assertRaises(Clinimetrics.ConfiguracionPendiente):
            configuracion()


if __name__ == "__main__":
    unittest.main()
