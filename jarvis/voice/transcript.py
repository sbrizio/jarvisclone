# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (main.py: _clean_transcript, _is_repeat_chunk). Modifiche: i pezzi NON vengono rifilati, perché Gemini mette già
# gli spazi dove servono e una parola può arrivare spezzata in due pezzi ("confer" + "mo").
"""Pulizia delle trascrizioni di Gemini Live e testo accumulato per turno."""
import re

_CTRL_RE = re.compile(r"<ctrl\d+>", re.I)          # segnaposto che il modello a volte lascia nel testo
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f]")
REPEAT_MIN = 12  # sotto questa lunghezza un pezzo può ripetersi davvero ("sì, sì")


def clean(text: str | None) -> str:
    """Toglie i segnaposto <ctrlNN> e i caratteri di controllo. Gli spazi restano dove sono."""
    return _CONTROL_CHARS.sub("", _CTRL_RE.sub("", text or ""))


def is_repeat_chunk(chunk: str, previous: list[str]) -> bool:
    """True se il pezzo è già arrivato in questo turno.

    Un turno con uno strumento passa per più turn_complete, e l'API rimanda la coda della trascrizione: senza questo
    controllo la stessa risposta finirebbe due volte nel registro (osservato da Mark LV).
    """
    c = chunk.strip()
    if not c:
        return False
    prev = [p.strip() for p in previous if p.strip()]
    if len(c) < REPEAT_MIN:
        return bool(prev) and c == prev[-1]
    return c in " ".join(prev)


class TurnText:
    """Testo di un turno, accumulato pezzo per pezzo (senza doppioni)."""

    def __init__(self) -> None:
        self.parts: list[str] = []

    def add(self, chunk: str | None) -> bool:
        """Aggiunge un pezzo pulito. False se era vuoto o un doppione."""
        c = clean(chunk)
        if not c.strip() or is_repeat_chunk(c, self.parts):
            return False
        self.parts.append(c)
        return True

    @property
    def raw(self) -> str:
        """Pezzi uniti così come sono arrivati: serve a riconoscere una parola spezzata in due pezzi."""
        return "".join(self.parts)

    @property
    def text(self) -> str:
        return " ".join(self.raw.split())

    def reset(self) -> None:
        self.parts.clear()
