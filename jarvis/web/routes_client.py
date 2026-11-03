"""API per il client Mark LV, con la sua chiave (CLIENT_KEY). Senza CLIENT_KEY nel .env è tutto chiuso."""
import asyncio

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from jarvis import ha
from jarvis.policy import rules
from jarvis.web import auth, hub
from jarvis.web.routes_actions import ActionIn, ConfirmIn

router = APIRouter()


class ClientConfirmIn(BaseModel):
    confirm_id: str
    channel: str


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
    if body.channel not in ("voice", "visual"):
        raise HTTPException(status_code=400)
    return await hub.do_confirm(body.confirm_id, body.channel, f"mark-lv-{body.channel}")


@router.post("/api/client/reject")
async def api_client_reject(body: ConfirmIn, x_client_key: str | None = Header(None)):
    auth.require_client(x_client_key)
    return await hub.do_reject(body.confirm_id, "mark-lv")
