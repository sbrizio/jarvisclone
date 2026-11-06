"""WebSocket /audio: la voce. Un microfono alla volta, con DASHBOARD_KEY come la dashboard."""
import logging
from pathlib import Path

from fastapi import APIRouter, WebSocket
from fastapi.responses import FileResponse

from jarvis import events
from jarvis.voice.session import VoiceSession
from jarvis.web import auth

router = APIRouter()
log = logging.getLogger("jarvis.voice")
_busy = {"on": False}


@router.get("/voce")
async def voce(key: str | None = None):
    """Pagina minima di prova: microfono e casse. L'HUD è la fase 2."""
    auth.require_dashboard(key)
    return FileResponse(Path(__file__).parent / "static" / "voce.html", headers={"Cache-Control": "no-store"})


def make_session(ws: WebSocket) -> VoiceSession:
    return VoiceSession(ws)


@router.websocket("/audio")
async def audio_ws(ws: WebSocket):
    if not auth.dashboard_ok(ws.query_params.get("key", "")):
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
