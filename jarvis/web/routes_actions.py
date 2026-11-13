"""API della dashboard: richieste, rifiuti e WebSocket degli eventi. La dashboard non conferma: le conferme sono solo a
voce (voice/confirm.py); qui si vede e si annulla."""
import asyncio

from fastapi import APIRouter, Cookie, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from jarvis import machines, settings, shell
from jarvis.policy import confirmations
from jarvis.web import auth, hub

router = APIRouter()


class ActionIn(BaseModel):
    entity: str
    action: str


class ConfirmIn(BaseModel):
    confirm_id: str


class HostIn(BaseModel):
    host: str


@router.get("/api/health")
async def health():
    """Senza chiave: dice solo che Jarvis è vivo e quale versione (serve al controllo della fase 0)."""
    return {"status": "ok", "jarvis": "v3"}


@router.post("/api/request")
async def api_request(body: ActionIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await hub.handle_request(body.entity, body.action, "api")


@router.post("/api/reject")
async def api_reject(body: ConfirmIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await hub.do_reject(body.confirm_id, "dashboard")


@router.get("/api/machines")
async def api_machines(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    """Macchine, livelli e sessioni root, più il terminale delle sessioni. Solo letture."""
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return {"machines": await asyncio.to_thread(machines.inventory), "terminal": list(shell.TERMINAL)}


@router.post("/api/root/close")
async def api_root_close(body: HostIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await asyncio.to_thread(shell.close, body.host, "dashboard")


@router.post("/api/test/voice")
async def api_test_voice(body: ConfirmIn, x_jarvis_key: str | None = Header(None)):
    """Solo in modalità test: simula la conferma vocale. Fuori dalla modalità test non esiste (404)."""
    if not settings.get().test_mode:
        raise HTTPException(status_code=404)
    auth.require_dashboard(x_jarvis_key)            # solo con la chiave, mai col cookie
    return await hub.do_confirm(body.confirm_id, "voice", "test")


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    if not auth.ws_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    hub.clients.add(ws)
    await ws.send_json({"type": "hello", "test_mode": settings.get().test_mode,
                        "items": confirmations.list_pending(), "root_sessions": shell.list_sessions()})
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)
