"""Applicazione FastAPI. Avvio: uvicorn jarvis.web.app:app (il servizio jarvis-v2 arriva nel passo 5)."""
import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI

from jarvis import events, memory
from jarvis.policy import rules
from jarvis.web import auth, hub, routes_actions, routes_brain, routes_camera, routes_client, routes_devices, routes_pc, routes_voice


class HideKey(logging.Filter):
    """Nei log sostituisce la chiave negli indirizzi (/ws?key=XXXX) con ***, così non finisce nel journal."""
    _rx = re.compile(r"(key=)[^&\s\"']+", re.I)

    def _clean(self, v):
        return self._rx.sub(r"\1***", v) if isinstance(v, str) else v

    def filter(self, record):
        record.msg = self._clean(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(self._clean(a) for a in record.args)
        return True


for _name in ("uvicorn.error", "uvicorn.access"):
    logging.getLogger(_name).addFilter(HideKey())


@asynccontextmanager
async def lifespan(app):
    if not os.environ.get("DASHBOARD_KEY"):
        raise RuntimeError("DASHBOARD_KEY mancante nel .env: il server non parte senza chiave")
    rules.risk_table()  # un entities.yaml non valido blocca l'avvio, come nel v1
    if not auth.keys_distinct():
        logging.getLogger("jarvis").warning(
            "CLIENT_KEY uguale a DASHBOARD_KEY: accesso Mark LV chiuso finché non si usa una chiave diversa")
    events.attach_loop(asyncio.get_running_loop())
    unsubs = [events.subscribe(hub.send_all), events.subscribe(memory.record)]
    task = asyncio.create_task(hub.expiry_loop())
    try:
        yield
    finally:
        task.cancel()
        for u in unsubs:
            u()
        events.attach_loop(None)


def create_app() -> FastAPI:
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(routes_actions.router)
    app.include_router(routes_client.router)
    app.include_router(routes_camera.router)
    app.include_router(routes_voice.router)
    app.include_router(routes_devices.router)
    app.include_router(routes_brain.router)
    app.include_router(routes_pc.router)
    return app


app = create_app()
