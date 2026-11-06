# Il testo di prompt.txt è adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit
# 4d4035c (core/prompt.txt). Sostituzione semplice come il suo _render_prompt: una graffa nel testo non rompe l'avvio.
"""Prompt di sistema della voce: testo fisso più persona, ora, server ed entità della configurazione."""
import time
from pathlib import Path

from jarvis import ops, settings
from jarvis.brain import memory
from jarvis.policy import rules
from jarvis.policy.untrusted import untrusted

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def _entities() -> str:
    by: dict[str, list[str]] = {}
    for eid in rules.risk_table():
        domain, name = eid.split(".", 1)
        by.setdefault(domain, []).append(name)
    return "\n".join(f"{d}: {', '.join(v)}" for d, v in by.items())


def build() -> str:
    p = settings.get().config["persona"]
    now = time.localtime()
    notes = memory.index()
    values = {"memoria": untrusted("note", notes) if notes else "Nessuna nota.", "nome": p["nome"], "tono": p["tono"], "lunghezza": p["lunghezza"],
              "ora": f"{GIORNI[now.tm_wday]} {time.strftime('%d/%m/%Y %H:%M', now)}",
              "server": ops.describe_hosts(), "entita": _entities()}
    text = (Path(__file__).parent / "prompt.txt").read_text()
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text.strip()
