"""Quando una frase detta a voce vale come conferma. Regola nel codice, mai decisa dal modello.

Vale come conferma solo se contiene la parola "confermo" (parola intera, maiuscole indifferenti) e nessuna
parola di rifiuto. Usata dal client Mark LV oggi e dalla voce di Jarvis nella fase 1.
"""
import re

YES = re.compile(r"\bconfermo\b", re.I)
# rispetto al v1 c'è in più "non": "non confermo" non deve valere come conferma
NO = re.compile(r"\b(no|non|annulla|fermati|stop|lascia stare)\b", re.I)


def is_confirmation(text: str | None) -> bool:
    text = text or ""
    return bool(YES.search(text)) and not NO.search(text)


def is_refusal(text: str | None) -> bool:
    return bool(NO.search(text or ""))


# Parole che somigliano a "confermo" ma non lo sono ("confirmo", "confermato", "conferma"): non valgono mai come
# conferma, ma vale la pena registrarle, perché dicono quanto spesso la trascrizione sbaglia la parola.
NEAR = re.compile(r"\bconf[ei]rm\w*", re.I)


def is_near_miss(text: str | None) -> bool:
    """True se la frase ha una parola simile a "confermo" ma non "confermo" (serve solo al registro)."""
    text = text or ""
    return bool(NEAR.search(text)) and not YES.search(text)
