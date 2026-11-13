"""Chat, memoria e casa per la dashboard. Stesse chiavi della dashboard; niente qui conferma un'azione."""
import asyncio

from fastapi import APIRouter, Cookie, Header
from pydantic import BaseModel

from jarvis import ha, house
from jarvis.brain import chat, conversation, memory
from jarvis.voice import prompt
from jarvis.web import auth, hub

router = APIRouter()


class ChatIn(BaseModel):
    text: str


class ForgetIn(BaseModel):
    categoria: str = ""
    titolo: str


class SceneIn(BaseModel):
    nome: str


@router.post("/api/chat")
async def api_chat(body: ChatIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await chat.ask(body.text)


@router.get("/api/chat/history")
async def api_chat_history(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return [{"ts": t, "who": w, "channel": c, "text": x} for t, w, c, x in conversation.recent(limit=40)]


@router.get("/api/memory")
async def api_memory(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    """Tutto quello che Jarvis sa: il profilo (si cambia in config/profilo.md) e le note."""
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return {"profilo": prompt.profile(), "note": await asyncio.to_thread(memory.all_notes)}


@router.post("/api/memory/forget")
async def api_forget(body: ForgetIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    res = await asyncio.to_thread(memory.forget, body.categoria, body.titolo, "dashboard")
    await hub.report(res)
    return res


@router.get("/api/house")
async def api_house(x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    data = house.load()
    try:
        states = await asyncio.to_thread(ha.all_states)
    except Exception:                    # HA spento: la mappa si vede lo stesso, senza stati
        states = {}
    wanted = set(house.entities())
    return {"stanze": data["stanze"], "postazioni": data["postazioni"], "scene": sorted(house.scenes()),
            "attiva": house.ACTIVE["postazione"],
            "stati": {e: {"state": s.get("state"), "nome": (s.get("attributes") or {}).get("friendly_name")}
                      for e, s in states.items() if e in wanted}}


@router.post("/api/scene")
async def api_scene(body: SceneIn, x_jarvis_key: str | None = Header(None), jarvis_device: str | None = Cookie(None)):
    auth.require_dashboard(x_jarvis_key, jarvis_device)
    return await hub.run_scene(body.nome, "dashboard")
