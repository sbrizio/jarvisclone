"""Fine sessione: dalle frasi della conversazione si salvano al massimo 3 fatti che vale la pena ricordare.

Il testo esce dalla VM solo dopo redact, verso il router llm.py (fila normale). Ogni fatto passa da memory.remember,
che rifiuta segreti, la parola di conferma e testi di comandi. Una sessione con meno di due frasi di Stefano non
produce niente.
"""
import json
import logging
import re

from jarvis import llm
from jarvis.brain import memory
from jarvis.policy.redact import redact

log = logging.getLogger("jarvis.recap")
MAX_FACTS = 3
MAX_CHARS = 4000
CATEGORIES = ("preferenze", "note", "problemi", "esiti", "casa", "lab")

SYSTEM = ("Ricevi la trascrizione di una conversazione tra Stefano e il suo assistente Jarvis. Estrai al massimo 3 fatti "
          "che valga la pena ricordare per settimane: preferenze di Stefano, cose che ha detto di sé, della casa o "
          "dell'homelab, esiti di problemi risolti o azioni importanti. Niente chiacchiere, saluti, orari, domande "
          "senza risposta. Mai password, chiavi, codici, indirizzi, testi di comandi o nomi di file di sistema: "
          "descrivi a parole. Rispondi SOLO con JSON: [{\"categoria\": \"preferenze|note|problemi|esiti|casa|lab\", "
          "\"titolo\": \"2-5 parole\", \"testo\": \"una frase\"}], oppure [] se non c'è niente.")


def _parse(content) -> list:
    text = re.sub(r"^```(?:json)?|```$", "", str(content or "").strip(), flags=re.M).strip()
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def save(lines: list[tuple[str, str]]) -> list[dict]:
    """lines: (chi, testo) in ordine, chi = "stefano" o "jarvis". Restituisce i fatti salvati."""
    if sum(1 for who, t in lines if who == "stefano" and t.strip()) < 2:
        return []
    text = redact("\n".join(f"{who}: {t}" for who, t in lines if t.strip()))[-MAX_CHARS:]
    try:
        _, msg, _ = llm.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                             max_tokens=400)
    except RuntimeError as e:
        log.warning("riassunto di fine sessione non riuscito: %s", str(e)[:80])
        return []
    saved = []
    for fact in _parse(msg.get("content"))[:MAX_FACTS]:
        if not isinstance(fact, dict) or fact.get("categoria") not in CATEGORIES:
            continue
        title, body = str(fact.get("titolo", ""))[:40], str(fact.get("testo", ""))
        if memory.remember(fact["categoria"], title, body).get("status") == "ok":
            saved.append({"categoria": fact["categoria"], "titolo": title})
    return saved
