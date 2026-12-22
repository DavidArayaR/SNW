"""Confirmación agrupada de resultados conocidos. Nunca reintenta peticiones a Meta."""
from concurrent.futures import Future
from queue import Queue, Empty
import threading
import time

import pymysql
import db
from snw.pacientes.telefono import normalizar_telefono


class Resultados:
    def __init__(self, jid, job, tabla):
        self.jid = jid
        self.job = job
        self.tabla = tabla
        self.cola = Queue()
        self.hilo = threading.Thread(target=self._consumir, daemon=True)

    def __enter__(self):
        self.hilo.start()
        return self

    def __exit__(self, *args):
        self.cola.put(None)
        self.hilo.join()

    def confirmar(self, d, ok, mid, error):
        futuro = Future()
        self.cola.put((futuro, d, ok, mid, error))
        futuro.result()

    def _consumir(self):
        while True:
            primero = self.cola.get()
            if primero is None:
                return
            lote = [primero]
            # Cada productor espera el commit antes de comenzar otro envío.
            fin = time.monotonic() + .015
            try:
                while len(lote) < 12:
                    lote.append(self.cola.get(timeout=max(0, fin - time.monotonic())))
            except Empty:
                pass
            try:
                for intento in range(3):
                    try:
                        self._guardar(sorted(lote, key=lambda x: x[1]["id"]))
                        break
                    except pymysql.err.OperationalError as exc:
                        if exc.args[0] not in (1205, 1213) or intento == 2:
                            raise
                        time.sleep(.05 * (intento + 1))
            except Exception as exc:
                for futuro, *_ in lote:
                    futuro.set_exception(exc)
            else:
                for futuro, *_ in lote:
                    futuro.set_result(None)

    def _guardar(self, lote):
        j = self.job
        em = j["emisor"]
        cols = db.columnas_tabla(self.tabla, j["ambiente"])
        if "estado" not in cols:
            raise RuntimeError("No se pudo verificar la tabla de pacientes")
        pruebas = {normalizar_telefono(n) for n in db.config_get("numeros_prueba_prod", "").split(",")}
        with db.conectar_rapido() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT id,telefono FROM {self.tabla} WHERE id IN %s ORDER BY id FOR UPDATE",
                        ([d["id"] for _,d,*_ in lote],))
            actuales = {p["id"]: normalizar_telefono(p["telefono"] or "") for p in cur.fetchall()}
            if any(actuales.get(d["id"]) != d["telefono"] for _,d,*_ in lote):
                raise RuntimeError("Cambió un destinatario antes de guardar el resultado")
            cur.executemany(
                "INSERT INTO log_envios (envio_id,paciente_id,nombre_paciente,numero_telefono,mensaje,"
                "plantilla_clave,estado_envio,descripcion_error,whatsapp_message_id,estado_whatsapp,"
                "area_id,tabla_pacientes,wa_phone_id,centro_codigo,numero_emisor,cm_prueba)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [(j["envio_id"],d["id"],d["nombre"],d["telefono"],d["mensaje"],j["plantilla"]["clave"],
                  "enviado" if ok else "error", error, mid if ok else None, "sent" if ok and mid else None,
                  j["area_id"],j["tabla_area"],em["phoneNumberId"] if ok and mid else None,
                  em["codigo"],em["phoneNumber"],int(j["ambiente"]=="desarrollo" or d["telefono"] in pruebas))
                 for _,d,ok,mid,error in lote])
            for ok in (False, True):
                ids = [d["id"] for _,d,aceptado,_,_ in lote if aceptado == ok]
                if not ids:
                    continue
                estado = "enviado" if ok else "error"
                cur.execute("UPDATE snw_despacho_turnos SET estado=%s WHERE job_id=%s"
                            " AND paciente_id IN %s AND estado='iniciado'", (estado, self.jid, ids))
                if cur.rowcount != len(ids):
                    raise RuntimeError("Cambió la reserva durante el despacho")
                cambios = ["estado=%s"]
                if ok:
                    cambios += [c + "=0" for c in ("interesado","no_interesado") if c in cols]
                    cambios += [c + "=NULL" for c in ("interes_plantilla_clave","interes_fecha") if c in cols]
                cur.execute(f"UPDATE {self.tabla} SET {','.join(cambios)} WHERE id IN %s", (estado, ids))
            conn.commit()
