"""Unico punto d'ingresso per le azioni su Home Assistant: rules -> confirmations -> ha."""
import requests

from jarvis import audit, ha
from jarvis.policy import confirmations, rules


def execute(entity: str, action: str, by: str) -> dict:
    """Esegue davvero. Va chiamata SOLO dopo il via libera di rules (o di una conferma)."""
    domain = entity.split(".")[0]
    base = {"entity": entity, "action": action}
    try:
        if action == "read" and domain == "weather":
            return {**base, "status": "ok", **ha.weather(entity)}
        if action == "read":
            return {**base, "status": "ok", "state": ha.get_state(entity).get("state")}
        ha.call_service(domain, action, entity)
        audit.log(entity, action, by, "EXECUTED")
        return {**base, "status": "ok"}
    except requests.RequestException as e:
        audit.log(entity, action, by, "ERROR")
        return {**base, "status": "error", "detail": str(e)[:200]}


def request_action(entity: str, action: str, by: str = "voce") -> dict:
    """Richiesta del modello, della dashboard o di Mark LV."""
    base = {"entity": entity, "action": action}
    verdict = rules.decide(entity, action)
    if verdict == "deny":
        audit.log(entity, action, by, "DENIED")
        return {**base, "status": "denied"}
    if verdict == "allow":
        return execute(entity, action, by)
    return confirmations.add(entity, action, rules.risk_of(entity), by,
                             run=lambda confirmed_by: execute(entity, action, confirmed_by))
