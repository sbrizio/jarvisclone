"""Chiavi di accesso. Se una chiave manca nel .env, quell'accesso è chiuso (mai aperto per errore).

DASHBOARD_KEY = la dashboard: vede, chiede e annulla; non conferma (le conferme sono solo a voce).
CLIENT_KEY    = Mark LV: può confermare solo le medium, a voce, con il testo sentito che contiene "confermo".
Se le due chiavi coincidono, l'accesso client resta chiuso: una chiave sola non deve aprire entrambi gli accessi.
Al posto di DASHBOARD_KEY vale anche il cookie di un dispositivo ricordato (devices.py). Sui WebSocket il cookie vale
solo se la pagina è la nostra (Origin uguale a Host): il browser manda i cookie anche da altri siti.
"""
import os
import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, WebSocket

from jarvis.web import devices


def _match(given: str | None, env_name: str) -> bool:
    expected = os.environ.get(env_name, "")
    return bool(expected) and bool(given) and secrets.compare_digest(given, expected)


def keys_distinct() -> bool:
    client, dash = os.environ.get("CLIENT_KEY", ""), os.environ.get("DASHBOARD_KEY", "")
    return not (client and dash and secrets.compare_digest(client, dash))


def dashboard_ok(key: str | None, device: str | None = None) -> bool:
    return _match(key, "DASHBOARD_KEY") or devices.check(device)


def ws_ok(ws: WebSocket) -> bool:
    if _match(ws.query_params.get("key", ""), "DASHBOARD_KEY"):
        return True
    origin = urlparse(ws.headers.get("origin") or "").netloc
    return bool(origin) and origin == ws.headers.get("host") and devices.check(ws.cookies.get(devices.COOKIE))


def client_ok(key: str | None) -> bool:
    return keys_distinct() and _match(key, "CLIENT_KEY")


def require_dashboard(key: str | None, device: str | None = None) -> None:
    if not dashboard_ok(key, device):
        raise HTTPException(status_code=401)


def require_client(key: str | None) -> None:
    if not client_ok(key):
        raise HTTPException(status_code=401)
