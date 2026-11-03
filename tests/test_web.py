"""Server web: chiavi, modalità test, WebSocket, flusso di conferma, Mark LV, telecamera, bus degli eventi."""
import asyncio
import logging

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis import camera, events, memory
from jarvis.web import app as webapp
from tests.conftest import CLIENT_KEY, DASHBOARD_KEY

H = {"X-Jarvis-Key": DASHBOARD_KEY}


@pytest.fixture
def client():
    with TestClient(webapp.create_app()) as c:
        yield c


def test_health_senza_chiave(client):
    assert client.get("/api/health").json() == {"status": "ok", "jarvis": "v2"}


@pytest.mark.parametrize("path,body", [("/api/request", {"entity": "light.prova", "action": "turn_on"}),
                                       ("/api/confirm", {"confirm_id": "abc"}),
                                       ("/api/reject", {"confirm_id": "abc"}),
                                       ("/api/camera", {"on": True})])
def test_senza_chiave_401(client, path, body):
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json=body, headers={"X-Jarvis-Key": "sbagliata"}).status_code == 401
    assert client.post(path, json=body, headers={"X-Jarvis-Key": ""}).status_code == 401


def test_niente_documentazione_automatica(client):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(p).status_code == 404


def test_test_voice_404_fuori_da_modalita_test(client):
    r = client.post("/api/test/voice", json={"confirm_id": "abc"}, headers=H)
    assert r.status_code == 404


def test_test_voice_in_modalita_test(monkeypatch, fake_ha):
    monkeypatch.setenv("JARVIS_TEST_MODE", "1")
    with TestClient(webapp.create_app()) as c:
        assert c.post("/api/test/voice", json={"confirm_id": "abc"}).status_code == 401
        cid = c.post("/api/request", json={"entity": "switch.media", "action": "turn_on"}, headers=H).json()["confirm_id"]
        assert c.post("/api/test/voice", json={"confirm_id": cid}, headers=H).json()["status"] == "ok"


def test_ws_senza_chiave_chiuso(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws?key=sbagliata") as ws:
            ws.receive_json()


def test_ws_hello(client):
    with client.websocket_connect(f"/ws?key={DASHBOARD_KEY}") as ws:
        assert ws.receive_json() == {"type": "hello", "test_mode": False, "items": []}


def _until(ws, kind):
    for _ in range(20):
        m = ws.receive_json()
        if m["type"] == kind:
            return m
    raise AssertionError(f"nessun messaggio {kind}")


def test_flusso_high_da_dashboard(client, fake_ha):
    with client.websocket_connect(f"/ws?key={DASHBOARD_KEY}") as ws:
        ws.receive_json()  # hello
        r = client.post("/api/request", json={"entity": "button.riavvia", "action": "press"}, headers=H).json()
        assert r["status"] == "needs_confirmation" and r["risk"] == "high"
        assert _until(ws, "tool")["text"] == "button.riavvia → press"
        assert _until(ws, "confirm")["text"] == f"button.riavvia press: serve conferma, codice {r['confirm_id']}"
        pend = _until(ws, "pending")["items"]
        assert pend[0]["confirm_id"] == r["confirm_id"] and pend[0]["needs"] == "both"

        w = client.post("/api/confirm", json={"confirm_id": r["confirm_id"]}, headers=H).json()
        assert w["status"] == "waiting" and w["missing"] == ["voice"]
        assert _until(ws, "confirm")["text"].endswith("manca voce")
        assert not [c for c in fake_ha.calls if c[0] == "POST"]   # la dashboard da sola non basta

        assert client.post("/api/reject", json={"confirm_id": r["confirm_id"]}, headers=H).json()["status"] == "rejected"
        assert _until(ws, "denied")["text"] == "button.riavvia press: rifiutato"
    # il registro recente ha visto gli eventi con testo
    assert [k for _, k, _ in memory.RECENT][:2] == ["tool", "confirm"]


def test_richiesta_negata(client, fake_ha):
    r = client.post("/api/request", json={"entity": "light.altro", "action": "turn_on"}, headers=H).json()
    assert r == {"entity": "light.altro", "action": "turn_on", "status": "denied"}


# ---- Mark LV ----

def test_client_chiuso_senza_client_key(client):
    # CLIENT_KEY non è impostata nei test: anche una chiave vuota non deve passare
    assert client.get("/api/catalog", headers={"X-Client-Key": ""}).status_code == 401
    assert client.get("/api/catalog", headers={"X-Client-Key": "qualunque"}).status_code == 401


def test_client_con_chiave(monkeypatch, fake_ha):
    monkeypatch.setenv("CLIENT_KEY", CLIENT_KEY)
    hk = {"X-Client-Key": CLIENT_KEY}
    with TestClient(webapp.create_app()) as c:
        assert c.get("/api/catalog", headers={"X-Client-Key": DASHBOARD_KEY}).status_code == 401
        cat = c.get("/api/catalog", headers=hk).json()
        assert {i["id"] for i in cat} >= {"light.prova", "switch.alta"}
        r = c.post("/api/client/request", json={"entity": "switch.media", "action": "turn_on"}, headers=hk).json()
        assert r["status"] == "needs_confirmation"
        assert c.post("/api/client/confirm", json={"confirm_id": r["confirm_id"], "channel": "gesto"},
                      headers=hk).status_code == 400
        res = c.post("/api/client/confirm", json={"confirm_id": r["confirm_id"], "channel": "visual"}, headers=hk).json()
        assert res["status"] == "ok"


# ---- telecamera ----

def test_telecamera_senza_dispositivo(client):
    r = client.post("/api/camera", json={"on": True}, headers=H).json()
    assert r["status"] == "error" and "nessun dispositivo" in r["detail"]


def test_telecamera_sorgente(client):
    with client.websocket_connect(f"/camsrc?key={DASHBOARD_KEY}") as src:
        assert client.post("/api/camera", json={"on": True}, headers=H).json()["status"] == "ok"
        assert src.receive_json() == {"type": "camera", "on": True}
        assert client.post("/api/camera", json={"on": False}, headers=H).json()["state"] == "telecamera spenta"
        assert src.receive_json() == {"type": "camera", "on": False}
    camera.reset()


# ---- avvio, log, bus ----

def test_avvio_rifiutato_senza_dashboard_key(monkeypatch):
    monkeypatch.delenv("DASHBOARD_KEY")
    with pytest.raises(RuntimeError, match="DASHBOARD_KEY"):
        with TestClient(webapp.create_app()):
            pass


def test_chiave_nascosta_nei_log():
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s "%s"', ("1.2.3.4", "GET /ws?key=SEGRETA&x=1"), None)
    webapp.HideKey().filter(rec)
    assert "SEGRETA" not in rec.getMessage() and "key=***" in rec.getMessage()


def test_bus_eventi():
    got = []

    async def good(m):
        got.append(m)

    async def bad(m):
        raise ValueError("rotto")

    async def main():
        unsub = events.subscribe(bad)
        events.subscribe(good)
        await events.publish(events.ev("result", "ciao", source="ops"))
        unsub()
        await events.publish({"type": "frame", "data": None})
        events.attach_loop(asyncio.get_running_loop())
        assert events.publish_threadsafe({"type": "x"})
        await asyncio.sleep(0.05)

    asyncio.run(main())
    events.clear()
    assert got[0]["text"] == "ciao" and got[0]["source"] == "ops"
    assert [m["type"] for m in got] == ["result", "frame", "x"]
    assert events.publish_threadsafe({"type": "y"}) is False   # nessun loop: non si blocca, restituisce False


def test_memoria_filtra():
    async def main():
        await memory.record({"type": "frame", "data": "x"})
        await memory.record({"type": "pending", "items": []})
        await memory.record({"type": "say", "text": "a" * 1000})
    asyncio.run(main())
    assert len(memory.RECENT) == 1 and len(memory.RECENT[0][2]) == 600
