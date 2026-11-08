"""WebSocket /audio: la voce. Un microfono alla volta, con DASHBOARD_KEY come la dashboard."""
import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Cookie, Header, WebSocket
from fastapi.responses import FileResponse

from jarvis import events, hud
from jarvis.voice.session import VoiceSession
from jarvis.web import auth

router = APIRouter()
log = logging.getLogger("jarvis.voice")
_busy = {"on": False}


STATIC = Path(__file__).parent / "static"


@router.get("/")
async def home():
    """L'HUD. La pagina non contiene dati: arrivano da /api/hud e /ws, che chiedono la chiave."""
    return FileResponse(STATIC / "hud.html", headers={"Cache-Control": "no-store"})


@router.get("/voice.js")
async def voice_js():
    return FileResponse(STATIC / "voice.js", headers={"Cache-Control": "no-store"})


@router.get("/api/hud")
async def api_hud(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await asyncio.to_thread(hud.snapshot)


@router.get("/voce")
async def voce(key: str | None = None, jarvis_device: str | None = Cookie(None)):
    """Pagina minima di prova: microfono e casse."""
    auth.require_dashboard(key, jarvis_device)
    return FileResponse(STATIC / "voce.html", headers={"Cache-Control": "no-store"})


def make_session(ws: WebSocket) -> VoiceSession:
    return VoiceSession(ws)


@router.websocket("/audio")
async def audio_ws(ws: WebSocket):
    if not auth.ws_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    if _busy["on"]:
        await ws.send_json({"type": "busy"})
        await ws.close()
        return
    _busy["on"] = True
    try:
        await make_session(ws).run()
    except Exception as e:
        log.error("sessione vocale: %s", type(e).__name__)
        await events.publish(events.ev("error", "Sessione vocale interrotta"))
    finally:
        _busy["on"] = False
