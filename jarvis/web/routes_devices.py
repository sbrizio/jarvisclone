"""Dispositivi ricordati e abbinamento del kiosk (devices.py). Il token sta solo nel cookie httpOnly."""
import asyncio

from fastapi import APIRouter, Cookie, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from jarvis.web import auth, devices
from jarvis.web.routes_voice import STATIC

router = APIRouter()


class NameIn(BaseModel):
    name: str = ""


class IdIn(BaseModel):
    id: str


class PairIn(BaseModel):
    code: str
    name: str = ""


def _set_cookie(request: Request, response: Response, token: str) -> None:
    # Secure solo in https: in casa la dashboard gira anche in http, dove un cookie Secure non tornerebbe mai
    response.set_cookie(devices.COOKIE, token, max_age=devices.DAYS * 86400, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")


@router.post("/api/devices/remember")
async def api_remember(body: NameIn, request: Request, response: Response,
                       x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    token = await asyncio.to_thread(devices.remember, body.name, "dashboard")
    _set_cookie(request, response, token)
    return {"status": "ok", "id": devices.device_id(token)}


@router.get("/api/devices")
async def api_devices(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    current = devices.device_id(jarvis_device)
    return [{**d, "current": d["id"] == current} for d in await asyncio.to_thread(devices.list_devices)]


@router.post("/api/devices/revoke")
async def api_revoke(body: IdIn, response: Response,
                     x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    if not await asyncio.to_thread(devices.revoke, body.id, "dashboard"):
        raise HTTPException(status_code=404)
    if body.id == devices.device_id(jarvis_device):
        response.delete_cookie(devices.COOKIE, path="/")
    return {"status": "ok"}


@router.post("/api/devices/pair-code")
async def api_pair_code(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return devices.new_pair_code("dashboard")


@router.get("/pair")
async def pair_page():
    """Pagina del kiosk: chiede il codice mostrato dalla dashboard. Non contiene dati."""
    return FileResponse(STATIC / "pair.html", headers={"Cache-Control": "no-store"})


@router.post("/api/devices/pair")
async def api_pair(body: PairIn, request: Request, response: Response):
    """Senza chiave: vale solo il codice a 6 cifre, una volta, entro 5 minuti, al massimo 5 tentativi."""
    token = await asyncio.to_thread(devices.pair, body.code.strip(), body.name or "kiosk")
    if not token:
        raise HTTPException(status_code=403, detail="codice non valido o scaduto")
    _set_cookie(request, response, token)
    return {"status": "ok"}
