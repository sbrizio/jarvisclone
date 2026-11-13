"""Client dell'API di Proxmox in sola lettura: elenco di VM e container del cluster.

Token di sola lettura creato da Stefano (ruolo PVEAuditor), in .env come PROXMOX_TOKEN = "utente@realm!nome=segreto".
Senza token l'elenco è vuoto e valgono solo gli host di hosts.yaml. Si legge e basta: nessuna chiamata qui cambia
qualcosa su Proxmox.
"""
import os
import threading
import time

import requests

from jarvis import settings
from jarvis.policy import rules

CACHE_SECONDS = 60
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "guests": None}


def _cfg() -> dict:
    return settings.get().config.get("proxmox") or {}


def configured() -> bool:
    return bool(os.environ.get("PROXMOX_TOKEN")) and bool(_cfg().get("api_host"))


def _fetch() -> list[dict]:
    c = _cfg()
    verify = c.get("ca_file") or bool(c.get("verify_tls", True))
    r = requests.get(f"https://{c['api_host']}:{int(c.get('port', 8006))}/api2/json/cluster/resources",
                     params={"type": "vm"}, timeout=10, verify=verify,
                     headers={"Authorization": f"PVEAPIToken={os.environ['PROXMOX_TOKEN']}"})
    r.raise_for_status()
    rows = []
    for g in r.json().get("data") or []:
        if g.get("template"):
            continue
        rows.append({"vmid": int(g["vmid"]), "name": str(g.get("name") or g["vmid"]), "node": g.get("node"),
                     "type": "ct" if g.get("type") == "lxc" else "vm", "status": g.get("status")})
    return sorted(rows, key=lambda g: g["vmid"])


def guests() -> list[dict] | None:
    """VM e container dal cluster, al massimo una richiesta ogni CACHE_SECONDS. None = API non configurata o giù."""
    if not configured():
        return None
    with _lock:
        if _cache["guests"] is None or time.time() - _cache["at"] >= CACHE_SECONDS:
            try:
                _cache["guests"] = _fetch()
            except (requests.RequestException, ValueError, KeyError):
                _cache["guests"] = None
            _cache["at"] = time.time()
        return _cache["guests"]


def never_stop_vmids() -> set[int]:
    """VMID delle macchine che non si fermano mai, dai nomi visti nell'ultimo elenco. Niente rete: solo la cache."""
    return {g["vmid"] for g in (_cache["guests"] or []) if rules.never_stop(g["name"])}


def reset() -> None:
    with _lock:
        _cache.update(at=0.0, guests=None)
