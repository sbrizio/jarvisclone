"""Regole di rischio per Home Assistant. Codice puro: niente rete, niente file oltre a entities.yaml.

Decide il codice, mai il modello:
  - entità non elencata in entities.yaml          -> deny
  - azione non prevista per il tipo di entità      -> deny
  - read su entità elencata                        -> allow
  - altra azione: low -> allow, medium/high        -> confirm
"""
import re

from jarvis import settings

# Macchine che non si fermano mai. Sta nel codice e non in un YAML: vale anche se un giorno entrano in hosts.yaml
# o in entities.yaml. Si possono leggere, non toccare.
NEVER_STOP = ("opnsense",)

VALID_RISKS = ("low", "medium", "high")

ALLOWED_ACTIONS = {
    "light": {"read", "turn_on", "turn_off"},
    "switch": {"read", "turn_on", "turn_off"},
    "button": {"press"},
    "sensor": {"read"},
    "binary_sensor": {"read"},
    "weather": {"read"},
    "todo": {"read"},
    "media_player": {"read", "turn_on", "turn_off", "media_play", "media_pause",
                     "media_next_track", "media_previous_track", "volume_up", "volume_down"},
    "vacuum": {"read", "start", "stop", "return_to_base"},
    "script": {"turn_on"},
}


def load_risk_table(entities: dict) -> dict[str, str]:
    """Da entities.yaml a {entity_id: rischio}. Un rischio non valido blocca l'avvio."""
    table = {}
    for section, items in (entities or {}).items():
        if section == "defaults" or not isinstance(items, list):
            continue
        for item in items:
            if item.get("risk") not in VALID_RISKS:
                raise ValueError(f"Rischio non valido per {item.get('id')}")
            table[item["id"]] = item["risk"]
    return table


_cache: dict = {}


def risk_table() -> dict[str, str]:
    """Tabella dei rischi della configurazione corrente (calcolata una volta per configurazione)."""
    s = settings.get()
    if _cache.get("settings") is not s:
        _cache["settings"], _cache["table"] = s, load_risk_table(s.entities)
    return _cache["table"]


def risk_of(entity_id: str) -> str | None:
    return risk_table().get(entity_id)


def allowed_actions(entity_id: str) -> set[str]:
    return ALLOWED_ACTIONS.get(entity_id.split(".")[0], set())


def never_stop(*names) -> bool:
    """True se uno dei nomi riguarda una macchina dell'elenco, comunque sia scritto (OPNsense, opn-sense)."""
    text = re.sub(r"[^a-z0-9]", "", " ".join(str(n) for n in names).lower())
    return any(n in text for n in NEVER_STOP)


def decide(entity_id: str, action: str, table: dict[str, str] | None = None) -> str:
    """'deny', 'allow' o 'confirm'."""
    table = risk_table() if table is None else table
    if entity_id not in table:
        return "deny"
    if action != "read" and never_stop(entity_id):
        return "deny"
    if action not in ALLOWED_ACTIONS.get(entity_id.split(".")[0], set()):
        return "deny"
    if action == "read":
        return "allow"
    return "allow" if table[entity_id] == "low" else "confirm"
