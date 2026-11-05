# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (core/gemini.py: live_model, note_live_failure, is_quota_error, is_gone_error). Modifiche: scala in config.yaml,
# si rispetta il retryDelay di Google, a scala finita pick() dà None (si passa alla riserva) invece di insistere.
"""Scala dei modelli Live. Si cambia gradino solo per quota o modello non disponibile: una chiave sbagliata o la rete
giù non sono colpa del modello, e scendere porterebbe tutta la scala contro lo stesso muro."""
import re
import time
from typing import Callable

from jarvis import settings

QUOTA_PAUSE = 5 * 60
GONE_PAUSE = 6 * 60 * 60
_RETRY = re.compile(r"retryDelay['\"]?\s*:\s*['\"]?(\d+)")


def kind_of(err) -> str | None:
    """'quota', 'gone', oppure None se il modello non c'entra."""
    text = str(err)
    low = text.lower()
    if "api key" in low or "api_key" in low:
        return None
    if re.search(r"\b429\b", text) or "resource_exhausted" in low or "quota" in low:
        return "quota"
    if re.search(r"\b40[34]\b", text) or "not found" in low or "is not supported" in low or "permission" in low:
        return "gone"
    return None


def retry_seconds(err) -> int | None:
    m = _RETRY.search(str(err))
    return int(m.group(1)) if m else None


class LiveLadder:
    def __init__(self, models: list[str] | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.models = list(models or settings.get().config["voice"]["live_models"])
        self.clock = clock
        self._until: dict[str, float] = {}

    def pick(self) -> str | None:
        """Il primo modello non in pausa. None = tutti in pausa: si passa alla riserva."""
        now = self.clock()
        return next((m for m in self.models if self._until.get(m, 0.0) <= now), None)

    def note_failure(self, model: str, err) -> bool:
        """True se il modello va in pausa e conviene provare il gradino dopo."""
        kind = kind_of(err)
        if kind is None:
            return False
        pause = GONE_PAUSE if kind == "gone" else max(QUOTA_PAUSE, retry_seconds(err) or 0)
        self._until[model] = self.clock() + pause
        return True

    def paused(self) -> dict[str, int]:
        """{modello: secondi di pausa rimasti}, per la dashboard."""
        now = self.clock()
        return {m: int(u - now) for m, u in self._until.items() if u > now}
