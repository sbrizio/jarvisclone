"""Unico punto d'ingresso per le azioni su Home Assistant: rules -> confirmations -> ha."""
import requests

from jarvis import audit, ha
from jarvis.policy import confirmations, rules


def execute(entity: str, action: str, by: str, brightness: int | None = None) -> dict:
    """Esegue davvero. Va chiamata SOLO dopo il via libera di rules (o di una conferma)."""
    domain = entity.split(".")[0]
    base = {"entity": entity, "action": action}
    try:
        if action == "read" and domain == "weather":
            return {**base, "status": "ok", **ha.weather(entity)}
        if action == "read":
            return {**base, "status": "ok", "state": ha.get_state(entity).get("state")}
        ha.call_service(domain, action, entity, {"brightness_pct": brightness} if brightness else None)
        audit.log(entity, action, by, "EXECUTED")
        return {**base, "status": "ok"}
    except requests.RequestException as e:
        audit.log(entity, action, by, "ERROR")
        return {**base, "status": "error", "detail": str(e)[:200]}


def _brightness(entity: str, action: str, value) -> int | None | bool:
    """Luminosità in percentuale (1-100): solo per light turn_on. False = valore non accettato."""
    if value in (None, ""):
        return None
    try:
        pct = int(value)
    except (TypeError, ValueError):
        return False
    return pct if entity.startswith("light.") and action == "turn_on" and 1 <= pct <= 100 else False


def request_action(entity: str, action: str, by: str = "voce", brightness=None) -> dict:
    """Richiesta del modello, della dashboard o di Mark LV. brightness: percentuale, solo per light turn_on."""
    base = {"entity": entity, "action": action}
    brightness = _brightness(entity, action, brightness)
    verdict = "deny" if brightness is False else rules.decide(entity, action)
    if verdict == "deny":
        audit.log(entity, action, by, "DENIED")
        return {**base, "status": "denied"}
    if verdict == "allow":
        return execute(entity, action, by, brightness)
    return confirmations.add(entity, action, rules.risk_of(entity), by,
                             run=lambda confirmed_by: execute(entity, action, confirmed_by, brightness))
