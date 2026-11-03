"""Telecamera del dispositivo con la dashboard: accesa su richiesta, si spegne da sola, foto per il cervello.

Come il v1; i messaggi passano dal bus degli eventi invece che da camera.bind().
La sorgente (il browser con ?camera=1) si collega a /camsrc e manda fotogrammi JPEG.
"""
import asyncio
import base64
import time

from jarvis import events

MAX_SECONDS = 120  # spegnimento automatico
MAX_FRAME = 500_000
state = {"src": None, "active": False, "until": 0.0, "last": None, "last_t": 0.0, "wd": None}


async def _say(kind, text):
    await events.publish(events.ev(kind, text))


async def _send_src(msg):
    src = state["src"]
    if src is None:
        return False
    try:
        await src.send_json(msg)
        return True
    except Exception:
        return False


async def _watchdog():
    while state["active"]:
        await asyncio.sleep(2)
        if state["active"] and time.time() > state["until"]:
            await set_on(False, "timer")


async def set_on(on: bool, by: str, seconds: float = MAX_SECONDS) -> dict:
    if on:
        if state["src"] is None:
            return {"status": "error",
                    "detail": "nessun dispositivo con telecamera collegato (dashboard aperta con ?camera=1)"}
        was = state["active"]
        state["active"] = True
        state["until"] = max(state["until"], time.time() + seconds) if was else time.time() + seconds
        await _send_src({"type": "camera", "on": True})
        if not was:
            await _say("result", f"Telecamera accesa da {by}: si spegne da sola tra {int(seconds)} secondi")
        if not state["wd"] or state["wd"].done():
            state["wd"] = asyncio.create_task(_watchdog())
        return {"status": "ok", "state": "telecamera accesa, visibile in dashboard"}

    was = state["active"]
    state["active"], state["until"], state["last"] = False, 0.0, None
    await _send_src({"type": "camera", "on": False})
    await events.publish({"type": "frame", "data": None})
    if was:
        await _say("result", f"Telecamera spenta ({by})")
    return {"status": "ok", "state": "telecamera spenta"}


async def on_frame(data: bytes) -> None:
    if not state["active"] or len(data) > MAX_FRAME:
        return
    state["last"], state["last_t"] = data, time.time()
    await events.publish({"type": "frame", "data": base64.b64encode(data).decode()})


async def snapshot(timeout: float = 6.0) -> bytes | None:
    t0 = time.time()
    if not state["active"]:
        r = await set_on(True, "jarvis", seconds=30)
        if r["status"] != "ok":
            return None
    while time.time() - t0 < timeout:
        if state["last"] and state["last_t"] >= t0:
            return state["last"]
        await asyncio.sleep(0.2)
    if state["last"] and time.time() - state["last_t"] < 3:
        return state["last"]
    return None


def reset() -> None:
    """Stato iniziale (serve ai test)."""
    wd = state.get("wd")
    if wd and not wd.done():
        wd.cancel()
    state.update({"src": None, "active": False, "until": 0.0, "last": None, "last_t": 0.0, "wd": None})
