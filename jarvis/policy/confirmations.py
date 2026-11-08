"""Azioni in attesa di conferma: per Home Assistant e per le operazioni sui server.

Regole:
  - le conferme arrivano solo a voce (canale "voice"); la dashboard serve a vedere e ad annullare
  - medium: basta UNA conferma a voce
  - high:   servono DUE conferme a voce separate. Dopo la prima l'elenco risulta cambiato (last_change), così la
            seconda vale solo per una frase iniziata dopo: una frase sola non può confermare due volte
  - ogni attesa scade (confirm_timeout_seconds, o ttl indicato); scaduta = da richiedere da capo
  - un rischio diverso da medium/high viene trattato come high (per sicurezza)

Ogni attesa porta con sé la funzione run(by) che esegue l'azione dopo l'approvazione: run riceve chi ha dato
l'ultima conferma, così il registro dice chi ha sbloccato l'azione.
"""
import secrets
import threading
import time
from typing import Callable

from jarvis import audit, settings

CHANNELS = ("voice",)
NEEDED = {"medium": 1, "high": 2}

_lock = threading.Lock()
_pending: dict[str, dict] = {}
_changed_at = 0.0  # ultimo istante in cui l'elenco delle attese è cambiato (aggiunta, rimozione, scadenza)


def _touch(now: float | None = None) -> None:
    global _changed_at
    _changed_at = time.time() if now is None else now


def _new_id() -> str:
    while True:
        cid = secrets.token_hex(3)  # 6 caratteri, come nel v1
        if cid not in _pending:
            return cid


def _purge() -> None:
    now = time.time()
    for cid in [c for c, p in _pending.items() if now > p["expires"]]:
        p = _pending.pop(cid)
        _touch(now)
        audit.log(p["entity"], p["action"], "system", "EXPIRED")


def add(entity: str, action: str, risk: str, by: str, run: Callable[[str], dict],
        detail: str = "", ttl: int | None = None) -> dict:
    """Mette in attesa un'azione. entity è l'entità HA o un'etichetta (es. 'nodo1: riavvia servizio ncpa')."""
    if risk not in ("medium", "high"):
        risk = "high"
    now = time.time()
    with _lock:
        cid = _new_id()
        _pending[cid] = {"entity": entity, "action": action, "risk": risk, "by": by,
                         "created": now, "expires": now + (ttl or settings.get().confirm_ttl),
                         "got": [], "run": run, "detail": detail}
        _touch(now)
    audit.log(entity, action, by, "PENDING")
    return {"entity": entity, "action": action, "status": "needs_confirmation",
            "confirm_id": cid, "risk": risk}


def list_pending() -> list[dict]:
    with _lock:
        _purge()
        return [{"confirm_id": cid, "entity": p["entity"], "action": p["action"],
                 "risk": p["risk"], "expires": p["expires"], "got": list(p["got"]),
                 "needs": NEEDED[p["risk"]],
                 "detail": p.get("detail", "")}
                for cid, p in _pending.items()]


def get(cid: str) -> dict | None:
    """Vista in sola lettura di un'attesa (la voce della fase 1 la usa per sapere da quando ascoltare il 'confermo')."""
    with _lock:
        _purge()
        p = _pending.get(cid)
        if not p:
            return None
        return {"confirm_id": cid, "entity": p["entity"], "action": p["action"], "risk": p["risk"],
                "created": p["created"], "expires": p["expires"], "got": list(p["got"])}


def confirm(cid: str, channel: str, by: str) -> dict:
    """channel: solo 'voice'. high richiede due conferme, medium una."""
    if channel not in CHANNELS:
        return {"status": "error", "detail": "canale non valido", "confirm_id": cid}
    with _lock:
        _purge()
        p = _pending.get(cid)
        if not p:
            return {"status": "expired", "confirm_id": cid}
        p["got"].append(channel)
        base = {"entity": p["entity"], "action": p["action"], "confirm_id": cid}
        if len(p["got"]) < NEEDED[p["risk"]]:
            _touch()   # la seconda conferma deve venire da una frase iniziata da qui in poi
            audit.log(p["entity"], p["action"], by, f"CONFIRM_VOICE_{len(p['got'])}")
            return {**base, "status": "waiting", "missing": ["voice"], "got": list(p["got"]), "needs": NEEDED[p["risk"]],
                    "detail": "Prima conferma ricevuta. Ripeti l'azione in breve e chiedi la seconda conferma."}
        _pending.pop(cid)
        _touch()
    audit.log(p["entity"], p["action"], by, "CONFIRMED")
    return p["run"](by)


def reject(cid: str, by: str) -> dict:
    with _lock:
        p = _pending.pop(cid, None)
        if p:
            _touch()
    if not p:
        return {"status": "expired", "confirm_id": cid}
    audit.log(p["entity"], p["action"], by, "REJECTED")
    return {"status": "rejected", "entity": p["entity"], "action": p["action"], "confirm_id": cid}


def last_change() -> float:
    """Istante dell'ultimo cambiamento dell'elenco delle attese. La conferma a voce vale solo per frasi iniziate
    dopo: un "confermo" detto quando le attese erano due non deve valere per quella rimasta."""
    with _lock:
        _purge()
        return _changed_at


def clear() -> None:
    """Svuota le attese (serve ai test)."""
    global _changed_at
    with _lock:
        _pending.clear()
        _changed_at = 0.0
