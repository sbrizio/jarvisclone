"""Agent dei computer: abbinamento, coda dei comandi (long-poll), esiti; elenco, revoca e installatori per la dashboard."""
import asyncio
import base64
from pathlib import Path

from fastapi import APIRouter, Cookie, Header, HTTPException, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from jarvis import events, pcs, settings
from jarvis.web import auth

router = APIRouter()
AGENT_DIR = Path(__file__).resolve().parent.parent.parent / "agent" / "pc"


class EnrollIn(BaseModel):
    code: str
    name: str = ""
    os: str = ""


class ResultIn(BaseModel):
    id: str
    ok: bool
    output: str = ""
    image: str | None = None


class IdIn(BaseModel):
    id: str


def _agent(token: str | None) -> dict:
    dev = pcs.check(token)
    if not dev:
        raise HTTPException(status_code=401)
    return dev


@router.post("/api/pc/enroll")
async def api_enroll(body: EnrollIn):
    """Senza chiave: vale solo il codice a 6 cifre della dashboard, una volta, entro 5 minuti, 5 tentativi."""
    token = await asyncio.to_thread(pcs.enroll, body.code.strip(), body.name, body.os)
    if not token:
        raise HTTPException(status_code=403, detail="codice non valido o scaduto")
    await events.publish(events.ev("result", f"Computer abbinato: {body.name or 'computer'}"))
    return {"token": token}


@router.get("/api/pc/next")
async def api_next(x_jarvis_agent: str | None = Header(None)):
    dev = _agent(x_jarvis_agent)
    cmd = await asyncio.to_thread(pcs.next_command, dev["id"], 25)
    return cmd if cmd else Response(status_code=204)


@router.post("/api/pc/result")
async def api_result(body: ResultIn, x_jarvis_agent: str | None = Header(None)):
    dev = _agent(x_jarvis_agent)
    if not pcs.deliver(dev, body.id, body.ok, body.output, body.image):
        raise HTTPException(status_code=404)
    if body.image:
        await events.publish({"type": "pc_screenshot", "computer": dev["name"]})
    return {"status": "ok"}


@router.post("/api/pc/code")
async def api_code(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return pcs.new_code("dashboard")


@router.get("/api/pcs")
async def api_pcs(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await asyncio.to_thread(pcs.list_pcs)


@router.post("/api/pcs/revoke")
async def api_revoke(body: IdIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    if not await asyncio.to_thread(pcs.revoke, body.id, "dashboard"):
        raise HTTPException(status_code=404)
    return {"status": "ok"}


@router.get("/api/pc/screenshot/{name}")
async def api_screenshot(name: str, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    shot = pcs.SCREENSHOTS.get(name)
    if not shot:
        raise HTTPException(status_code=404)
    try:
        png = base64.b64decode(shot["png"], validate=True)
    except ValueError:
        raise HTTPException(status_code=404)
    return Response(png, media_type="image/png", headers={"Cache-Control": "no-store"})


def installer(system: str) -> str:
    """Script d'installazione con dentro agent, CA e indirizzo del server: niente da scaricare a parte."""
    agent = (AGENT_DIR / "jarvis_agent.py").read_text()
    ca = (settings.get().state_dir / "ca.crt").read_text().strip()
    server = f"https://{(settings.get().config.get('jarvis') or {}).get('host', '192.168.1.230')}"
    if system == "windows":
        if "\n'@" in agent or "\n'@" in ca:
            raise ValueError("contenuto non incorporabile")
        head = f"$AGENT = @'\n{agent}\n'@\n$CA = @'\n{ca}\n'@\n$SERVER = '{server}'\n"
        return head + (AGENT_DIR / "install-windows.ps1").read_text()
    marker = "JARVIS_AGENT_EOF"
    if marker in agent:
        raise ValueError("contenuto non incorporabile")
    body = (AGENT_DIR / "install-mac.sh").read_text().split("\n", 1)
    head = (f"AGENT=$(cat <<'{marker}'\n{agent}\n{marker}\n)\nCA=$(cat <<'{marker}'\n{ca}\n{marker}\n)\n"
            f"SERVER='{server}'\n")
    return body[0] + "\n" + head + body[1]


@router.get("/api/pc/installer/{system}")
async def api_installer(system: str, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    if system not in ("windows", "mac"):
        raise HTTPException(status_code=404)
    try:
        text = await asyncio.to_thread(installer, system)
    except OSError:
        raise HTTPException(status_code=503, detail="manca state/ca.crt: va copiato dalla CA di Caddy")
    name = "installa-jarvis-agent.ps1" if system == "windows" else "installa-jarvis-agent.sh"
    return PlainTextResponse(text, headers={"Content-Disposition": f"attachment; filename={name}"})
