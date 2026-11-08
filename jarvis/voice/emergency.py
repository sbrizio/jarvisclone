"""Modalità di emergenza: comandi semplici riconosciuti dal codice quando tutta la catena LLM è esaurita.

Solo letture e azioni low. Nessuna conferma: senza il cervello quello che chiede conferma non si tocca.
"""
import re

from jarvis import actions, ops, settings
from jarvis.policy import rules

ON, OFF = ("accendi", "accendere", "attiva"), ("spegni", "spegnere", "disattiva")
STATUS = ("stato", "come sta", "com'è messo", "come è messo", "funziona")
_IGNORE = {"switch", "smart", "plug", "socket", "sonoff", "t34", "del", "della", "dei", "il", "la", "le", "i", "lo",
           "sul", "su", "nel", "di", "e", "1"}
HELP = "Il cervello è a riposo: capisco solo luci, prese e stato dei server."
NEEDS_CONFIRM = "Questo chiede una conferma a voce: riprova quando la voce completa è tornata."


def _stems(text: str) -> set[str]:
    return {w[:4] for w in re.split(r"[^\wàèéìòù]+", text.lower()) if w and w not in _IGNORE}


def _find_entity(text: str) -> str | None:
    """L'entità con più parole in comune. None se non ce n'è una o se due sono pari."""
    wanted = _stems(text) - _stems(" ".join(ON + OFF + STATUS))
    scores = {}
    for eid in rules.risk_table():
        common = len(wanted & _stems(eid.split(".", 1)[1].replace("_", " ")))
        if common:
            scores[eid] = common
    best = sorted(scores.items(), key=lambda kv: -kv[1])
    if not best or (len(best) > 1 and best[0][1] == best[1][1]):
        return None
    return best[0][0]


def _find_host(text: str) -> str | None:
    low = re.sub(r"nodo un[oa]", "nodo1", re.sub(r"nodo due", "nodo2", text.lower()))
    return next((h for h in sorted(settings.get().hosts, key=len, reverse=True) if h in low), None)


def answer(text: str) -> str:
    low = text.lower()
    action = "turn_on" if any(w in low for w in ON) else "turn_off" if any(w in low for w in OFF) else None
    if action:
        eid = _find_entity(low)
        if eid is None:
            return "Non ho capito quale. " + HELP
        if rules.decide(eid, action) != "allow":
            return NEEDS_CONFIRM
        res = actions.request_action(eid, action, "emergenza")
        return "Fatto." if res.get("status") == "ok" else "Non ci sono riuscito."
    if any(w in low for w in STATUS):
        host = _find_host(low)
        if host:
            res = ops.server_op(host, "status", by="emergenza")
            return f"{host} risponde." if res.get("status") == "ok" else f"{host} non risponde."
        eid = _find_entity(low)
        if eid and rules.decide(eid, "read") == "allow":
            res = actions.request_action(eid, "read", "emergenza")
            state = res.get("state")
            return f"Stato: {state}." if res.get("status") == "ok" and re.fullmatch(r"[\w. -]{1,30}", str(state)) else "Non lo so."
    return HELP
