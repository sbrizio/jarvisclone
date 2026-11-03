"""Regole di rischio per Home Assistant. Codice puro: niente rete, niente file oltre a entities.yaml.

Decide il codice, mai il modello:
  - entità non elencata in entities.yaml          -> deny
  - azione non prevista per il tipo di entità      -> deny
  - read su entità elencata                        -> allow
  - altra azione: low -> allow, medium/high        -> confirm
"""
from jarvis import settings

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


def decide(entity_id: str, action: str, table: dict[str, str] | None = None) -> str:
    """'deny', 'allow' o 'confirm'."""
    table = risk_table() if table is None else table
    if entity_id not in table:
        return "deny"
    if action not in ALLOWED_ACTIONS.get(entity_id.split(".")[0], set()):
        return "deny"
    if action == "read":
        return "allow"
    return "allow" if table[entity_id] == "low" else "confirm"
