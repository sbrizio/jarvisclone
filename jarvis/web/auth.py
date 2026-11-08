"""Chiavi di accesso. Se una chiave manca nel .env, quell'accesso è chiuso (mai aperto per errore).

DASHBOARD_KEY = la dashboard: vede, chiede e annulla; non conferma (le conferme sono solo a voce).
CLIENT_KEY    = Mark LV: può confermare solo le medium, a voce, con il testo sentito che contiene "confermo".
Se le due chiavi coincidono, l'accesso client resta chiuso: una chiave sola non deve aprire entrambi gli accessi.
"""
import os
import secrets

from fastapi import HTTPException


def _match(given: str | None, env_name: str) -> bool:
    expected = os.environ.get(env_name, "")
    return bool(expected) and bool(given) and secrets.compare_digest(given, expected)


def keys_distinct() -> bool:
    client, dash = os.environ.get("CLIENT_KEY", ""), os.environ.get("DASHBOARD_KEY", "")
    return not (client and dash and secrets.compare_digest(client, dash))


def dashboard_ok(key: str | None) -> bool:
    return _match(key, "DASHBOARD_KEY")


def client_ok(key: str | None) -> bool:
    return keys_distinct() and _match(key, "CLIENT_KEY")


def require_dashboard(key: str | None) -> None:
    if not dashboard_ok(key):
        raise HTTPException(status_code=401)


def require_client(key: str | None) -> None:
    if not client_ok(key):
        raise HTTPException(status_code=401)
