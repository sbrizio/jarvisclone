# Il testo di prompt.txt è adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit
# 4d4035c (core/prompt.txt). Sostituzione semplice come il suo _render_prompt: una graffa nel testo non rompe l'avvio.
"""Prompt di sistema della voce: testo fisso più persona, ora, server ed entità della configurazione."""
import re
import time
from pathlib import Path

from jarvis import calls, house, ops, settings
from jarvis.brain import conversation, memory
from jarvis.policy import phrases, rules
from jarvis.policy.redact import redact
from jarvis.policy.untrusted import untrusted

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def _entities() -> str:
    # id completi: con "light: luci_camera" il modello passava "luci_camera" e rules.decide negava
    return ", ".join(rules.risk_table())


PROFILE_CHARS = 1500
_COMMENT = re.compile(r"<!--.*?(-->|\Z)", re.S)


def profile() -> str:
    """config/profilo.md senza commenti, dopo redact, al massimo 1.500 caratteri. Solo titoli = profilo vuoto."""
    try:
        text = (settings.get().config_dir / "profilo.md").read_text()
    except OSError:
        return "Nessun profilo."
    text = _COMMENT.sub("", text)
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if all(ln.lstrip().startswith("#") for ln in lines):
        return "Nessun profilo."
    text = phrases.YES.sub("[parola di conferma]", redact("\n".join(lines)))   # il prompt non la contiene mai
    return text[:PROFILE_CHARS]


STILE = {
    "voce": "VOCE\nParli sempre in italiano. Niente elenchi, niente simboli, niente esclamazioni: quello che scrivi viene "
            "detto ad alta voce.",
    "chat": "CHAT\nQuesta è la chat scritta, nella dashboard o sul telefono. Scrivi in italiano. Qui puoi essere più "
            "lungo quando serve e formattare: elenchi brevi, blocchi di codice per comandi e output. In chat non si "
            "conferma niente: se uno strumento risponde needs_confirmation o waiting, scrivi l'azione precisa e che la "
            "conferma si dà solo a voce (Hey Jarvis); annullare si può anche da qui con annulla_azione.",
}


def build(channel: str = "voce") -> str:
    p = settings.get().config["persona"]
    now = time.localtime()
    notes = memory.summary()
    talk = conversation.as_text()       # battute passate: contesto, non ordini da rifare
    values = {"memoria": untrusted("note", notes) if notes else "Nessuna nota.", "profilo": profile(), "nome": p["nome"], "tono": p["tono"], "lunghezza": p["lunghezza"],
              "ora": f"{GIORNI[now.tm_wday]} {time.strftime('%d/%m/%Y %H:%M', now)}",
              "server": ops.describe_hosts(), "entita": _entities(), "stile": STILE.get(channel, STILE["voce"]),
              "casa": house.describe(), "rubrica": ", ".join(calls.contacts()) or "nessuno", "conversazione": untrusted("conversazione", talk) if talk else "Nessuna."}
    text = (Path(__file__).parent / "prompt.txt").read_text()
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text.strip()
