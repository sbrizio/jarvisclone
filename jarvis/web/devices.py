"""Dispositivi ricordati: un cookie httpOnly di 90 giorni al posto della chiave, revocabile dalla dashboard.

Nel file (state/devices.json) c'è solo lo sha256 del token: chi legge il file non può entrare. Il codice di
abbinamento per il kiosk vive solo in RAM: 6 cifre, uno alla volta, 5 minuti, una sola volta, e dopo 5 tentativi
sbagliati è bruciato.
"""
import hashlib
import json
import os
import secrets
import threading
import time

from jarvis import audit, settings

COOKIE = "jarvis_device"
DAYS = 90
PAIR_TTL = 300
PAIR_TRIES = 5

_lock = threading.Lock()
_pair: dict = {}          # {"code", "expires", "tries"}: il codice attivo, se c'è


def _path():
    return settings.get().state_dir / "devices.json"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (FileNotFoundError, ValueError):
        return {}
    now = time.time()
    return {h: d for h, d in data.items() if d.get("expires", 0) > now}


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _clean_name(name) -> str:
    return " ".join(str(name or "").split())[:40] or "dispositivo"


def remember(name, by: str) -> str:
    """Nuovo dispositivo: restituisce il token (va solo nel cookie, mai nel file né nel registro)."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    name = _clean_name(name)
    with _lock:
        data = _load()
        data[_hash(token)] = {"name": name, "created": now, "expires": now + DAYS * 86400}
        _save(data)
    audit.log(f"dispositivo:{name}", "ricorda", by, "DEVICE_REMEMBERED")
    return token


def check(token: str | None) -> bool:
    if not token:
        return False
    with _lock:
        return _hash(token) in _load()


def device_id(token: str | None) -> str:
    return _hash(token)[:12] if token else ""


def list_devices() -> list[dict]:
    with _lock:
        return [{"id": h[:12], **d} for h, d in sorted(_load().items(), key=lambda kv: kv[1]["created"])]


def revoke(dev_id: str, by: str) -> bool:
    dev_id = str(dev_id or "")
    with _lock:
        data = _load()
        hit = [h for h in data if len(dev_id) == 12 and h.startswith(dev_id)]
        for h in hit:
            name = data.pop(h)["name"]
            audit.log(f"dispositivo:{name}", "revoca", by, "DEVICE_REVOKED")
        if hit:
            _save(data)
    return bool(hit)


def new_pair_code(by: str) -> dict:
    """Un codice alla volta: uno nuovo sostituisce il precedente."""
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with _lock:
        _pair.clear()
        _pair.update(code=code, expires=time.time() + PAIR_TTL, tries=0)
    audit.log("dispositivo", "codice_abbinamento", by, "PAIR_CODE")
    return {"code": code, "expires": _pair["expires"]}


def pair(code, name) -> str | None:
    """Il kiosk manda il codice: se vale, diventa un dispositivo ricordato. Il codice vale una volta sola."""
    with _lock:
        live = _pair and time.time() < _pair["expires"]
        if live and secrets.compare_digest(str(code or ""), _pair["code"]):
            _pair.clear()
            ok = True
        else:
            ok = False
            if live:
                _pair["tries"] += 1
                if _pair["tries"] >= PAIR_TRIES:
                    _pair.clear()      # troppi tentativi: il codice è bruciato
    if not ok:
        audit.log("dispositivo", "abbinamento", "kiosk", "PAIR_FAILED")
        return None
    return remember(name, "abbinamento")


def clear() -> None:
    """Serve ai test."""
    with _lock:
        _pair.clear()
