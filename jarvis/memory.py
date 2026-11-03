"""Memoria di Jarvis.

Oggi: il registro recente (RECENT), cioè gli ultimi 60 eventi della dashboard che il cervello userà come
contesto. Nella fase 3 qui arrivano le note a lungo termine (ricorda / cerca_memoria).
"""
import collections
import time

RECENT_TYPES = {"heard", "say", "tool", "result", "error", "denied", "confirm"}
RECENT: collections.deque = collections.deque(maxlen=60)  # (istante, tipo, testo)


async def record(msg: dict) -> None:
    """Iscritto al bus degli eventi: tiene solo i messaggi con testo dei tipi utili, tagliati a 600 caratteri."""
    if msg.get("text") and msg.get("type") in RECENT_TYPES:
        RECENT.append((time.time(), msg["type"], str(msg["text"])[:600]))


def recent(since_seconds: float = 2 * 3600) -> list[tuple[float, str, str]]:
    cutoff = time.time() - since_seconds
    return [r for r in list(RECENT) if r[0] >= cutoff]
