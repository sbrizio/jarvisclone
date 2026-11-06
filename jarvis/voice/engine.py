"""Il contratto dei motori della voce: Live e riserva si usano allo stesso modo, la sessione non sa quale gira."""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

# kind: audio (pcm a 24 kHz) | heard, said (testo già senza segreti) | interrupted | connected ({model, resumed})
@dataclass
class Event:
    kind: str
    data: Any = None


Sink = Callable[[Event], Awaitable[None]]


class Engine(Protocol):
    async def run(self) -> str:
        """Tiene la conversazione. Torna il motivo della fine: 'stop', 'quota' (si passa alla riserva), 'chiave'."""

    async def send_audio(self, pcm: bytes) -> None: ...
    async def send_text(self, text: str) -> None: ...
    def speech(self, kind: str) -> None: ...     # il rilevatore di voce: "start" o "end"
    def interrupt(self) -> None: ...
    def stop(self) -> None: ...
