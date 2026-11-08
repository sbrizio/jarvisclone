"""API per il client Mark LV, con la sua chiave (CLIENT_KEY). Senza CLIENT_KEY nel .env è tutto chiuso.

Conferme da Mark LV: SOLO canale "voice", solo per azioni medium, e solo se il testo sentito contiene "confermo"
(policy/phrases.py). Le high vogliono due conferme con i tempi controllati dalla voce di Jarvis (voice/confirm.py),
che Mark LV non può garantire.
"""
import asyncio

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from jarvis import audit, ha
from jarvis.policy import confirmations, phrases, rules
from jarvis.web import auth, hub
from jarvis.web.routes_actions import ActionIn, ConfirmIn

router = APIRouter()
CLIENT_BY = "mark-lv-voice"


class ClientConfirmIn(BaseModel):
    confirm_id: str
    channel: str
    text: str  # la frase sentita da Mark LV: è un dato, la decisione la prende phrases.is_confirmation


@router.get("/api/catalog")
async def api_catalog(x_client_key: str | None = Header(None)):
    auth.require_client(x_client_key)
    return await asyncio.to_thread(ha.catalog, rules.risk_table(), rules.ALLOWED_ACTIONS)


@router.post("/api/client/request")
async def api_client_request(body: ActionIn, x_client_key: str | None = Header(None)):
    auth.require_client(x_client_key)
    return await hub.handle_request(body.entity, body.action, "mark-lv")


@router.post("/api/client/confirm")
async def api_client_confirm(body: ClientConfirmIn, x_client_key: str | None = Header(None)):
    auth.require_client(x_client_key)
    if body.channel == "visual":
        raise HTTPException(status_code=403, detail="le conferme si danno solo a voce")
    if body.channel != "voice":
        raise HTTPException(status_code=400)
    if (confirmations.get(body.confirm_id) or {}).get("risk") == "high":
        raise HTTPException(status_code=403, detail="le azioni high si confermano solo con la voce di Jarvis")
    if not phrases.is_confirmation(body.text):
        p = confirmations.get(body.confirm_id)
        audit.log(p["entity"] if p else f"codice_{body.confirm_id}", p["action"] if p else "confirm",
                  CLIENT_BY, "NOT_CONFIRMED")
        res = {"status": "not_confirmed", "confirm_id": body.confirm_id,
               "detail": "Il testo sentito non contiene 'confermo' (o contiene un rifiuto)."}
        await hub.report(res)
        return res
    return await hub.do_confirm(body.confirm_id, "voice", CLIENT_BY)


@router.post("/api/client/reject")
async def api_client_reject(body: ConfirmIn, x_client_key: str | None = Header(None)):
    auth.require_client(x_client_key)
    return await hub.do_reject(body.confirm_id, "mark-lv")
