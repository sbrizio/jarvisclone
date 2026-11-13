"""Chiamate, messaggi e timer sull'iPhone tramite i Comandi rapidi.

Un server non può far partire una chiamata su iPhone. Jarvis manda una notifica dall'app Home Assistant con la chiave
"shortcut": Stefano la tocca e parte il Comando rapido (Chiama, Manda messaggio, Timer). Il tocco è anche la sicurezza.
Si chiamano solo i contatti di config/rubrica.yaml. Il testo dei messaggi passa da redact.
"""
import re

import requests
import yaml

from jarvis import audit, ha, settings
from jarvis.policy.redact import redact

ACTIONS = {"chiama": "Chiama", "messaggio": "Manda messaggio", "timer": "Timer"}
MAX_TEXT = 300
_SERVICE = re.compile(r"mobile_app_[a-z0-9_]{1,60}")


def _cfg() -> dict:
    return settings.get().config.get("chiamate") or {}


def contacts() -> dict:
    try:
        data = yaml.safe_load((settings.get().config_dir / "rubrica.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {str(k).lower(): str(v) for k, v in (data.get("contatti") or {}).items()}


def request(azione: str, contatto: str = "", testo: str = "", minuti="", by: str = "voce") -> dict:
    azione = str(azione or "").lower().strip()
    base = {"entity": "iphone", "action": azione}
    if azione not in ACTIONS:
        return {**base, "status": "error", "detail": f"azioni: {', '.join(ACTIONS)}"}
    service = str(_cfg().get("notify") or "")
    if not _SERVICE.fullmatch(service):
        return {**base, "status": "error", "detail": "manca chiamate.notify in config.yaml (servizio mobile_app dell'iPhone)"}
    names = {**ACTIONS, **(_cfg().get("comandi") or {})}
    shortcut = {"name": str(names[azione])}
    if azione in ("chiama", "messaggio"):
        who = contacts().get(str(contatto or "").lower().strip())
        if not who:
            audit.log(f"iphone:{azione}", "contatto_non_abilitato", by, "DENIED")
            return {**base, "status": "denied", "detail": "contatto non in rubrica.yaml: lo abilita Stefano"}
        shortcut["contatto"] = who
        what = f"{'Chiama' if azione == 'chiama' else 'Messaggio a'} {who}"
    if azione == "messaggio":
        text = redact(str(testo or "").strip())
        if not text or len(text) > MAX_TEXT:
            return {**base, "status": "error", "detail": f"testo del messaggio vuoto o oltre {MAX_TEXT} caratteri"}
        shortcut["testo"] = text
    if azione == "timer":
        try:
            mins = int(minuti)
        except (TypeError, ValueError):
            mins = 0
        if not 1 <= mins <= 600:
            return {**base, "status": "error", "detail": "minuti da 1 a 600"}
        shortcut["minuti"] = str(mins)
        what = f"Timer di {mins} minuti"
    try:
        ha.notify(service, "Jarvis", f"{what}: tocca per avviare", {"shortcut": shortcut})
    except requests.RequestException as e:
        audit.log(f"iphone:{azione}", shortcut["name"].replace(" ", "_"), by, "ERROR")
        return {**base, "status": "error", "detail": str(e)[:200]}
    audit.log(f"iphone:{azione}", shortcut["name"].replace(" ", "_"), by, "NOTIFIED")
    return {**base, "status": "ok", "state": f"notifica mandata all'iPhone: {what}, parte quando Stefano la tocca"}
