"""HTTPS e app web: file pubblici senza dati, guida al certificato, cookie dietro Caddy, Caddyfile del repo."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis.web import app as webapp
from tests.conftest import DASHBOARD_KEY

H = {"X-Jarvis-Key": DASHBOARD_KEY}
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def client():
    with TestClient(webapp.create_app()) as c:
        yield c


@pytest.mark.parametrize("path,kind", [("/manifest.webmanifest", "application/manifest+json"),
                                       ("/icon-180.png", "image/png"), ("/icon-512.png", "image/png"),
                                       ("/ca", "text/html")])
def test_file_pubblici_senza_chiave(client, path, kind):
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith(kind)


def test_manifest_installabile(client):
    m = client.get("/manifest.webmanifest").json()
    assert m["start_url"] == "/" and m["display"] == "fullscreen" and m["background_color"] == "#03080e"
    assert {i["sizes"] for i in m["icons"]} >= {"192x192", "512x512"}


def test_niente_file_arbitrari(client):
    for p in ("/hud.html", "/ca.html", "/..%2fapp.py", "/conftest.py", "/qualunque.png"):
        assert client.get(p).status_code == 404


def test_pair_resta_raggiungibile(client):
    assert client.get("/pair").status_code == 200


def test_pagina_ha_manifest_e_parla(client):
    html = client.get("/").text
    assert 'rel="manifest"' in html and 'apple-touch-icon' in html and 'id="talk"' in html


def test_cookie_secure_dietro_https():
    """Dietro Caddy lo schema è https (uvicorn si fida di X-Forwarded-Proto da 127.0.0.1): il cookie è Secure."""
    with TestClient(webapp.create_app(), base_url="https://192.168.1.230") as c:
        r = c.post("/api/devices/remember", json={"name": "telefono"}, headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=strict" in cookie


def test_caddyfile_solo_ca_in_chiaro():
    text = (REPO / "deploy/Caddyfile").read_text()
    http_block = text.split("http://192.168.1.230")[1]
    assert "redir https://" in http_block and "reverse_proxy 127.0.0.1:8000" in text
    assert "tls internal" in text


def test_unit_ascolta_solo_in_locale():
    """Il servizio non è raggiungibile in chiaro dalla rete: solo Caddy ci arriva."""
    unit = (REPO / "deploy/jarvis-v2.service").read_text()
    assert "--host 127.0.0.1" in unit and "0.0.0.0" not in unit
