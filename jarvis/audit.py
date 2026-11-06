"""Registro delle azioni: logs/actions.log, una riga per evento.

Formato identico al v1:  AAAA-MM-GG HH:MM:SS STATO entità azione by=chi
"""
import re
import threading
import time

from jarvis import settings
from jarvis.policy.redact import redact

_lock = threading.Lock()
_SPACE = re.compile(r"\s+")


def _field(value) -> str:
    """Un campo = una parola: niente spazi né a capo, così una riga non può fingersi un'altra."""
    return _SPACE.sub("_", str(value).strip()) or "-"


def transcript(who: str, text: str) -> None:
    """Le trascrizioni stanno solo qui, senza segreti: mai nei log del servizio."""
    log(who, redact(text)[:500], "voce", "TRANSCRIPT")


def timing(what: str, seconds: float) -> None:
    """Un tempo misurato: mai testo né audio, solo il nome della fase e la durata."""
    log("tempo", f"{what}={seconds:.3f}s", "sistema", "TIMING")


def log(entity, action, by, status) -> None:
    path = settings.get().actions_log
    line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} {_field(status)} {_field(entity)} "
            f"{_field(action)} by={_field(by)}\n")
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(line)
