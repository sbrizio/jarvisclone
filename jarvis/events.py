"""Bus degli eventi in-process: chi produce un messaggio lo pubblica, chi è interessato si iscrive.

Sostituisce ops.bind(), ops.set_speaker() e camera.bind() del v1. Oggi sono iscritti la dashboard
(web/hub.py) e il registro recente (memory.py); nella fase 1 si iscriverà la voce, per leggere ad
alta voce gli esiti in background (eventi con source="ops").
"""
import asyncio
import logging
import time
from typing import Awaitable, Callable

Subscriber = Callable[[dict], Awaitable[None]]

log = logging.getLogger("jarvis.events")
_subs: list[Subscriber] = []
_loop: asyncio.AbstractEventLoop | None = None


def ev(kind: str, text: str, **data) -> dict:
    """Messaggio standard per dashboard e registro (stesso formato del v1)."""
    return {"type": kind, "ts": time.strftime("%H:%M:%S"), "text": text, **data}


def subscribe(fn: Subscriber) -> Callable[[], None]:
    """Iscrive fn; restituisce la funzione che la disiscrive."""
    if fn not in _subs:
        _subs.append(fn)

    def unsubscribe():
        if fn in _subs:
            _subs.remove(fn)

    return unsubscribe


async def publish(msg: dict) -> None:
    """Consegna msg a tutti gli iscritti. L'errore di un iscritto non ferma gli altri."""
    for fn in list(_subs):
        try:
            await fn(msg)
        except Exception:
            log.exception("iscritto agli eventi in errore")


def attach_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Il server indica il suo loop all'avvio: serve per pubblicare dai thread (operazioni in background)."""
    global _loop
    _loop = loop


def publish_threadsafe(msg: dict) -> bool:
    """Da un thread qualunque. False se il server non ha ancora indicato il loop (il messaggio va perso)."""
    if _loop is None or _loop.is_closed():
        return False
    asyncio.run_coroutine_threadsafe(publish(msg), _loop)
    return True


def clear() -> None:
    """Toglie tutti gli iscritti e il loop (serve ai test e allo spegnimento)."""
    _subs.clear()
    attach_loop(None)
