"""Comprueba el permiso del menú sin usar cuentas ni bases reales."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import db

PERMISO = "clinimetrics_acceso"


class MenuCliniMetrics(unittest.TestCase):
    def test_ruta_antes_de_los_estaticos_de_snw(self):
        from fastapi.testclient import TestClient
        from Clinimetrics.app.database import Settings

        router = self.snw.app.router
        inicio = [f for f in router.on_startup if f is not self.snw._arrancar_scheduler_programados]
        cierre = [f for f in router.on_shutdown if f is not self.snw._cerrar_trabajadores]
        cfg = Settings(env="test", root_path="/clinimetrics")
        with patch.object(router, "on_startup", inicio), patch.object(router, "on_shutdown", cierre), \
                patch("Clinimetrics.configuracion", return_value=cfg), TestClient(self.snw.app) as cliente:
            self.assertEqual(cliente.get("/").status_code, 200)
            self.assertIn("/clinimetrics/modules/", cliente.get("/clinimetrics/").text)
            self.assertEqual(cliente.get("/clinimetrics/api/health").status_code, 200)
            self.assertEqual(cliente.get("/api/clinimetrics").status_code, 404)

    def test_visibilidad_por_rol(self):
        self.assertNotIn(PERMISO, db.PERMISOS_BASICOS)
        for rol in ("administrador", "desarrollador"):
            self.assertIn(PERMISO, self.snw.permisos_efectivos({"rol": rol}))

    @classmethod
    def setUpClass(cls):
        with patch.object(db, "asegurar_tabla_config"), patch.object(
            db, "_cargar_config", return_value=(db.CONFIG_DEFAULTS.copy(), True)
        ), patch.object(db, "conectar", side_effect=AssertionError("BD aislada")):
            import main
        cls.snw = main

    def test_otorgar_y_revocar(self):
        admin = {"usuario": "admin@example.org", "rol": "administrador"}
        cuenta = {"usuario": "usuario@example.org", "rol": "usuario", "permisos": ["historial"]}

        def actualizar(usuario, **datos):
            self.assertEqual(usuario, cuenta["usuario"])
            cuenta["permisos"] = db._permisos_csv(datos["permisos"]).split(",")

        with patch.object(self.snw, "usuario_buscar", return_value=cuenta), patch.object(
            self.snw, "usuario_actualizar", side_effect=actualizar
        ), patch.object(self.snw, "auditoria_registrar") as auditoria:
            for permisos in (["historial", PERMISO], ["historial"]):
                resultado = self.snw.actualizar_usuario(
                    cuenta["usuario"], self.snw.UsuarioUpdIn(permisos=permisos), admin
                )
                self.assertEqual(resultado["permisos"], permisos)
                self.assertIn(PERMISO, auditoria.call_args.args[-1])
            self.assertEqual(auditoria.call_count, 2)


if __name__ == "__main__":
    unittest.main()
