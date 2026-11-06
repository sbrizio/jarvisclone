"""Dati dell'HUD: solo letture, con la chiave, e i server che non rispondono restano visibili."""
import pytest
from fastapi.testclient import TestClient

from jarvis import hud, ops, shell
from jarvis.web import app as webapp
from tests.conftest import DASHBOARD_KEY
from tests.test_ops import FakeSSH

STATUS = ("host: nodo1\nup 3 days, 2 hours\ndisco /: 12G usati su 40G (32%)\nRAM: 1024 MB usati su 2048 MB\n")
H = {"X-Jarvis-Key": DASHBOARD_KEY}


@pytest.fixture
def client(monkeypatch, fake_ha):
    monkeypatch.setattr(ops, "subprocess", FakeSSH(out=STATUS))
    hud._cache.update(at=0.0, data=None)
    with TestClient(webapp.create_app()) as c:
        yield c


def test_analisi_di_status():
    p = hud.parse_status(STATUS)
    assert (p["uptime"], p["disk_pct"], p["ram_pct"], p["ram"]) == ("3 days, 2 hours", 32, 50, "1.0 / 2.0 GB")
    assert hud.parse_status("altro")["ram_pct"] is None


def test_hud_senza_chiave_niente_dati(client):
    assert client.get("/api/hud").status_code == 401
    assert client.get("/").status_code == 200           # la pagina non contiene dati
    assert client.post("/api/root/close", json={"host": "nodo1"}).status_code == 401


def test_pannelli(client, fake_ha):
    d = client.get("/api/hud", headers=H).json()
    assert [g["name"] for g in d["guests"] + d["nodes"]] == ["nodo1", "pve"]
    assert d["guests"][0]["ram_pct"] == 50 and d["ha"]["ok"] is True and d["root_sessions"] == []


def test_ha_spento_i_server_restano(client, fake_ha):
    fake_ha.fail = 500
    d = client.get("/api/hud", headers=H).json()
    assert d["ha"]["ok"] is False and d["guests"][0]["online"] is True


def test_una_raccolta_sola_e_niente_nel_registro(client, monkeypatch, actions_log):
    fake = FakeSSH(out=STATUS)
    monkeypatch.setattr(ops, "subprocess", fake)
    client.get("/api/hud", headers=H)
    client.get("/api/hud", headers=H)
    assert len(fake.calls) == 2                         # due host, una volta sola
    assert actions_log() == []


def test_chiudi_sessione_dalla_dashboard(client):
    shell._sessions["nodo1"] = 9e12
    assert client.post("/api/root/close", json={"host": "nodo1"}, headers=H).json()["status"] == "ok"
    assert shell.list_sessions() == []


def test_host_che_non_risponde(client, monkeypatch):
    monkeypatch.setattr(ops, "subprocess", FakeSSH(rc=255, out=""))
    d = client.get("/api/hud", headers=H).json()
    assert d["guests"][0]["online"] is False
