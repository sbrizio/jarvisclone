"""Telecamera: accensione dalla dashboard e WebSocket della sorgente (/camsrc)."""
from fastapi import APIRouter, Cookie, Header, WebSocket
from pydantic import BaseModel

from jarvis import camera, events
from jarvis.web import auth

router = APIRouter()


class CameraIn(BaseModel):
    on: bool


@router.post("/api/camera")
async def api_camera(body: CameraIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await camera.set_on(body.on, "dashboard")


@router.websocket("/camsrc")
async def camsrc_ws(ws: WebSocket):
    if not auth.ws_ok(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    camera.state["src"] = ws
    await events.publish(events.ev("result", "Dispositivo telecamera collegato"))
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await camera.on_frame(msg["bytes"])
    except Exception:
        pass
    finally:
        if camera.state["src"] is ws:
            camera.state["src"] = None
            if camera.state["active"]:
                await camera.set_on(False, "dispositivo scollegato")
