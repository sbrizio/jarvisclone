"""Chiavi di accesso. Se una chiave manca nel .env, quell'accesso è chiuso (mai aperto per errore)."""
import os
import secrets

from fastapi import HTTPException


def _match(given: str | None, env_name: str) -> bool:
    expected = os.environ.get(env_name, "")
    return bool(expected) and bool(given) and secrets.compare_digest(given, expected)


def dashboard_ok(key: str | None) -> bool:
    return _match(key, "DASHBOARD_KEY")


def client_ok(key: str | None) -> bool:
    return _match(key, "CLIENT_KEY")


def require_dashboard(key: str | None) -> None:
    if not dashboard_ok(key):
        raise HTTPException(status_code=401)


def require_client(key: str | None) -> None:
    if not client_ok(key):
        raise HTTPException(status_code=401)
