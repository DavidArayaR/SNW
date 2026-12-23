"""Pruebas locales sin acceso a Reservo ni a la base de datos."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from snw.reservo import reservo_pacientes as rp, reservo_bases
from snw.seguridad import supresion


class BajasReservo(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(supresion, "_clave_hmac", return_value=bytes(32)))
        self.conn = MagicMock()
        self.conn.__enter__.return_value = self.conn
        self.cur = self.conn.cursor.return_value.__enter__.return_value
        self.cur.lastrowid = 42
        self.enterContext(patch.object(rp, "_db", return_value=self.conn))
        self.enterContext(patch.object(rp, "_obtener_job_base", return_value={
            "clinica_codigo": "SMPT", "fecha_desde": "2026-02-01", "fecha_hasta": "2026-02-28",
            "tratamiento_uuid": "ejemplo"}))
        self.pacientes = [dict(id=i, cliente_uuid=str(i), paciente_telefono=tel)
                          for i, tel in enumerate(("9 1111 1111", "+56922222222", "mal"), 1)]
        self.huella = supresion.huella_telefono("+56911111111")

    def preparar(self, baja, guardar=False, eliminado=False):
        self.cur.fetchall.side_effect = [self.pacientes, [{"huella": self.huella, "activo": baja}],
                                         [{"huella": self.huella}] if eliminado else [], []]
        self.cur.fetchone.side_effect = ([{"adquirido": 1}, None] if guardar else []) + [{"completada": 1}]

    def test_baja_entre_vista_previa_y_guardado(self):
        self.preparar(False)
        self.assertEqual(rp.previsualizar_base_contactos(1, "prueba")["para_guardar"], 2)
        self.preparar(True, guardar=True)
        base = rp.guardar_base_contactos(1, "prueba", "local")
        self.assertEqual((base["total"], base["bloqueados"], base["telefonos_excluidos"]), (1, 1, 1))
        self.assertEqual([v[5] for v in self.cur.executemany.call_args.args[1]], ["+56922222222"])

    def test_reincorporacion_y_supresion(self):
        for baja, eliminado, cantidad in [(True, False, 1), (False, False, 2), (False, True, 1)]:
            self.preparar(baja, eliminado=eliminado)
            self.assertEqual(rp.previsualizar_base_contactos(1, "prueba")["para_guardar"], cantidad)

    def test_todos_bloqueados_revierte(self):
        self.pacientes = self.pacientes[:1]
        self.preparar(True, guardar=True)
        with self.assertRaisesRegex(ValueError, "baja"):
            rp.guardar_base_contactos(1, "prueba", "local")
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()

    def test_baja_antes_de_publicar(self):
        self.cur.fetchone.side_effect = [{"adquirido": 1}, {"Field": "area_id"}, None, {"total": 0},
                                         {"completada": 1}]
        self.cur.fetchall.side_effect = [[dict(id=7, nombre="demo", area_id=None)],
            [dict(id=p["id"], telefono=p["paciente_telefono"], whatsapp_opt_out=0) for p in self.pacientes[:2]],
            [dict(huella=self.huella, activo=1)], [], []]
        with patch.object(reservo_bases, "conectar", return_value=self.conn):
            self.assertEqual(reservo_bases.integrar_bases(7), 1)
        copia = next(c.args for c in self.cur.execute.call_args_list
                     if c.args[0].startswith("INSERT INTO pacientes_reservo_7"))
        self.assertIn("id NOT IN", copia[0])
        self.assertEqual(copia[1], (7, [1]))


if __name__ == "__main__":
    unittest.main()
