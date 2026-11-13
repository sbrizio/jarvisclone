"""Conversazione condivisa tra voce e chat: una iniziata a voce continua in chat e viceversa.

Solo in RAM, ultime 40 battute. Prima di finire in un prompt il testo passa da redact e perde la parola di conferma:
il prompt non la contiene mai, nemmeno citata da Stefano.
"""
import collections
import threading
import time

from jarvis.policy import phrases
from jarvis.policy.redact import redact

TURNS: collections.deque = collections.deque(maxlen=40)     # (istante, chi, canale, testo)
MAX_TEXT = 1500
_lock = threading.Lock()


def add(who: str, channel: str, text) -> None:
    """who: "stefano" o "jarvis"; channel: "voce" o "chat". Frasi consecutive dello stesso canale e autore si uniscono."""
    if not isinstance(text, str) or not text.strip():
        return
    text = text.strip()
    with _lock:
        if TURNS and TURNS[-1][1] == who and TURNS[-1][2] == channel and time.time() - TURNS[-1][0] < 60:
            t, w, c, old = TURNS.pop()
            text = f"{old} {text}"
        TURNS.append((time.time(), who, channel, text[-MAX_TEXT:]))


def clean(text: str) -> str:
    return phrases.YES.sub("[parola di conferma]", redact(text))


def recent(seconds: float = 2 * 3600, limit: int = 20) -> list[tuple[float, str, str, str]]:
    cutoff = time.time() - seconds
    with _lock:
        rows = [r for r in TURNS if r[0] >= cutoff]
    return [(t, w, c, clean(x)) for t, w, c, x in rows[-limit:]]


def as_text(limit: int = 12, chars: int = 300) -> str:
    """Per il prompt della voce: le ultime battute, anche quelle scritte in chat."""
    rows = recent(limit=limit)
    return "\n".join(f"[{c}] {'Stefano' if w == 'stefano' else 'Jarvis'}: {x[:chars]}" for _, w, c, x in rows)


def clear() -> None:
    with _lock:
        TURNS.clear()
