"""Dispositivi ricordati (cookie httpOnly di 90 giorni), revoca dalla dashboard, abbinamento del kiosk con codice."""
import json
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis.web import app as webapp
from jarvis.web import devices
from tests.conftest import DASHBOARD_KEY

H = {"X-Jarvis-Key": DASHBOARD_KEY}


@pytest.fixture
def client():
    with TestClient(webapp.create_app()) as c:
        yield c


def _remember(c, name="pc"):
    r = c.post("/api/devices/remember", json={"name": name}, headers=H)
    assert r.status_code == 200
    return r


def test_ricorda_cookie_httponly_90_giorni(client):
    cookie = _remember(client).headers["set-cookie"].lower()
    assert "jarvis_device=" in cookie and "httponly" in cookie and "samesite=strict" in cookie
    assert f"max-age={90 * 86400}" in cookie
    assert "secure" not in cookie                       # in http un cookie Secure non tornerebbe mai


def test_col_cookie_si_entra_senza_chiave(client):
    assert client.get("/api/devices").status_code == 401
    _remember(client)
    assert client.get("/api/devices").status_code == 200
    assert client.post("/api/reject", json={"confirm_id": "abc"}).json()["status"] == "expired"


def test_nel_file_solo_lo_sha256(client, jroot):
    _remember(client)
    token = client.cookies.get(devices.COOKIE)
    text = (jroot / "state" / "devices.json").read_text()
    assert token not in text and devices._hash(token) in text
    assert (jroot / "state" / "devices.json").stat().st_mode & 0o777 == 0o600


def test_ricordare_richiede_la_chiave(client):
    assert client.post("/api/devices/remember", json={"name": "x"}).status_code == 401
    assert client.post("/api/devices/remember", json={"name": "x"}, headers={"X-Jarvis-Key": "no"}).status_code == 401
    assert client.get("/api/devices").status_code == 401
    assert client.post("/api/devices/pair-code").status_code == 401


def test_cookie_inventato_non_vale(client):
    client.cookies.set(devices.COOKIE, "inventato")
    assert client.get("/api/devices").status_code == 401


def test_revoca_dalla_dashboard(client):
    _remember(client)
    items = client.get("/api/devices").json()
    assert len(items) == 1 and items[0]["name"] == "pc" and items[0]["current"] is True
    assert client.post("/api/devices/revoke", json={"id": items[0]["id"]}, headers=H).status_code == 200
    client.cookies.clear()
    assert client.get("/api/devices", headers=H).json() == []
    assert client.post("/api/devices/revoke", json={"id": items[0]["id"]}, headers=H).status_code == 404


def test_revocato_non_entra_piu(client):
    _remember(client)
    token = client.cookies.get(devices.COOKIE)
    dev = client.get("/api/devices").json()[0]["id"]
    devices.revoke(dev, "test")
    client.cookies.set(devices.COOKIE, token)
    assert client.get("/api/devices").status_code == 401


def test_scaduto_non_entra(client, monkeypatch):
    _remember(client)
    later = time.time() + 91 * 86400
    monkeypatch.setattr(devices.time, "time", lambda: later)
    assert client.get("/api/devices").status_code == 401


def test_revoca_con_id_parziale_non_tocca_niente(client):
    _remember(client)
    assert not devices.revoke("", "test") and not devices.revoke("a", "test")
    assert len(devices.list_devices()) == 1


# ---------------- abbinamento del kiosk ----------------

def _code(c):
    return c.post("/api/devices/pair-code", headers=H).json()["code"]


def test_abbinamento_kiosk(client):
    code = _code(client)
    assert len(code) == 6 and code.isdigit()
    with TestClient(webapp.create_app()) as kiosk:
        assert kiosk.get("/pair").status_code == 200
        r = kiosk.post("/api/devices/pair", json={"code": code, "name": "orange pi"})
        assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
        assert kiosk.get("/api/devices").status_code == 200
    assert [d["name"] for d in devices.list_devices()] == ["orange pi"]


def test_codice_vale_una_volta(client):
    code = _code(client)
    assert client.post("/api/devices/pair", json={"code": code}).status_code == 200
    client.cookies.clear()
    assert client.post("/api/devices/pair", json={"code": code}).status_code == 403


def test_codice_scaduto(client, monkeypatch):
    code = _code(client)
    later = time.time() + devices.PAIR_TTL + 1
    monkeypatch.setattr(devices.time, "time", lambda: later)
    assert client.post("/api/devices/pair", json={"code": code}).status_code == 403


def test_codice_bruciato_dopo_5_tentativi(client, actions_log):
    code = _code(client)
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    for _ in range(devices.PAIR_TRIES):
        assert client.post("/api/devices/pair", json={"code": wrong}).status_code == 403
    assert client.post("/api/devices/pair", json={"code": code}).status_code == 403
    assert devices.list_devices() == []
    assert any("PAIR_FAILED" in line for line in actions_log())


def test_senza_codice_attivo_niente(client):
    for code in ("", "000000", "123456"):
        assert client.post("/api/devices/pair", json={"code": code}).status_code == 403


def test_codice_nuovo_sostituisce_il_vecchio(client):
    old = _code(client)
    new = _code(client)
    if old != new:
        assert client.post("/api/devices/pair", json={"code": old}).status_code == 403
    assert client.post("/api/devices/pair", json={"code": new}).status_code == 200


# ---------------- WebSocket ----------------

def test_ws_col_cookie_solo_dalla_nostra_pagina(client):
    _remember(client)
    with client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        assert ws.receive_json()["type"] == "hello"
    for origin in ("http://cattivo.example", None):
        headers = {"origin": origin} if origin else {}
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers=headers) as ws:
                ws.receive_json()


def test_ws_con_la_chiave_continua_a_funzionare(client):
    with client.websocket_connect(f"/ws?key={DASHBOARD_KEY}") as ws:
        assert ws.receive_json()["type"] == "hello"


def test_token_mai_nel_registro(client, actions_log):
    _remember(client, "pc studio")
    token = client.cookies.get(devices.COOKIE)
    log = "\n".join(actions_log())
    assert "DEVICE_REMEMBERED dispositivo:pc_studio ricorda by=dashboard" in log and token not in log
    assert json.loads((devices._path()).read_text())
