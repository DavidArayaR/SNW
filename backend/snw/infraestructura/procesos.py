"""Procesos hijos del servidor. No necesitan puertos ni credenciales adicionales."""
import asyncio
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import multiprocessing as mp
import sys

ctx = mp.get_context("spawn")
hijos = {}
finalizar = None
supervisor = None
webhooks = None
cupos = None
secundario = mp.current_process().name.startswith("snw-")


def _api():
    if "main" in sys.modules:
        return sys.modules["main"]
    principal = sys.modules.get("__mp_main__")
    if hasattr(principal, "procesar_job"):
        return principal
    import main
    return main


def _iniciar():
    global secundario
    secundario = True
    api = _api()
    api.instalar_registro_errores()
    api._ajustar_rendimiento()
    return api


def _procesar_webhook(payload):
    import db
    db.config_all(refresh=True)
    from snw.whatsapp.whatsapp_webhook import handler
    return handler.procesar(payload)


def _pool():
    return ProcessPoolExecutor(max_workers=2, mp_context=ctx, initializer=_iniciar)


async def webhook(payload):
    global webhooks
    async with cupos:
        pool = webhooks
        try:
            return await asyncio.get_running_loop().run_in_executor(pool, _procesar_webhook, payload)
        except BrokenProcessPool:
            if pool is webhooks:
                pool.shutdown(wait=False, cancel_futures=True)
                webhooks = _pool()
            raise


async def _ejecutar(rol, parada):
    api = _iniciar()
    tareas = [asyncio.create_task(api.loop_metricas())]
    tareas.extend(await api._tareas_rol(rol))
    while all(not t.done() for t in tareas):
        await asyncio.sleep(1)
        if parada.is_set() or not mp.parent_process().is_alive():
            api.cola.deteniendo.set()
            for t in tareas:
                t.cancel()
            await asyncio.gather(*tareas, return_exceptions=True)
            return
    for t in tareas:
        if t.done():
            t.result()
    raise RuntimeError(f"Terminó el worker {rol}")


def _worker(rol, parada):
    asyncio.run(_ejecutar(rol, parada))


def _lanzar(rol):
    p = ctx.Process(target=_worker, args=(rol, finalizar), name="snw-" + rol, daemon=True)
    p.start()
    hijos[rol] = p


async def _vigilar():
    while True:
        await asyncio.sleep(10)
        for rol, p in list(hijos.items()):
            if not p.is_alive():
                p.join()
                print(f"[WORKER] Reinicio de {rol}, salida {p.exitcode}", flush=True)
                _lanzar(rol)


def iniciar():
    global supervisor, webhooks, cupos, finalizar
    finalizar = ctx.Event()
    for rol in ("reservo", "envios", "interno"):
        _lanzar(rol)
    cupos = asyncio.Semaphore(8)
    webhooks = _pool()
    supervisor = asyncio.create_task(_vigilar())


async def cerrar():
    global supervisor, finalizar, webhooks, cupos
    if supervisor:
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)
    if finalizar is not None:
        finalizar.set()
    for p in hijos.values():
        await asyncio.to_thread(p.join, 15)
        if p.is_alive():
            p.kill()
            p.join()
    hijos.clear()
    if webhooks:
        await asyncio.to_thread(webhooks.shutdown)
    supervisor = finalizar = webhooks = cupos = None
