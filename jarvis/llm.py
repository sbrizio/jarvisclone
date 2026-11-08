"""Instradatore tra servizi compatibili OpenAI: se uno finisce la quota, passa al successivo.

Logica identica al v1; cambia solo da dove legge la configurazione (settings, letta a ogni chiamata).
"""
import os
import time

import requests

from jarvis import audit, settings

_cooldown: dict[str, float] = {}  # nome servizio -> istante fino a cui saltarlo


def providers(chain: str = "providers") -> list[dict]:
    """Servizi configurati che hanno la chiave nel .env, nell'ordine della fila. Una fila diversa da "providers"
    (es. deep_providers per approfondisci) finisce comunque con la fila normale: a quota finita si scende lì."""
    cfg = settings.get().llm
    items = (cfg.get(chain) or []) + ((cfg.get("providers") or []) if chain != "providers" else [])
    return [p for p in items if os.environ.get(p.get("key_env", ""))]


def status() -> dict[str, str]:
    now = time.time()
    return {p["name"]: ("pronto" if _cooldown.get(p["name"], 0) <= now
                        else f"in pausa ancora {int(_cooldown[p['name']] - now)}s") for p in providers()}


def chat(messages, tools=None, max_tokens=400, need_vision=False, chain="providers", timeout=30):
    """Restituisce (servizio, messaggio, usage). Solleva RuntimeError se nessuno risponde."""
    last = "nessun servizio configurato (mancano le chiavi nel .env?)"
    for p in providers(chain):
        now = time.time()
        if _cooldown.get(p["name"], 0) > now:
            last = f"{p['name']} in pausa"
            continue
        if need_vision and not p.get("vision"):
            continue
        body = {"model": p["model"], "messages": messages, "max_tokens": max_tokens, "temperature": 0.4}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        try:
            r = requests.post(p["base_url"].rstrip("/") + "/chat/completions",
                              headers={"Authorization": f"Bearer {os.environ[p['key_env']]}",
                                       "Content-Type": "application/json"},
                              json=body, timeout=timeout)
        except requests.RequestException as e:
            _cooldown[p["name"]] = now + 300
            audit.timing(f"llm_{p['name']}_errore", time.time() - now)
            audit.log(p["name"], "pausa=300s", "sistema", "LLM_PAUSE")
            last = f"{p['name']}: {str(e)[:120]}"
            continue
        audit.timing(f"llm_{p['name']}", time.time() - now)
        if r.status_code == 200:
            try:
                data = r.json()
                return p["name"], data["choices"][0]["message"], data.get("usage") or {}
            except (ValueError, KeyError, IndexError):
                last = f"{p['name']}: risposta non valida"
                _cooldown[p["name"]] = now + 300
                continue
        # 429 = quota/frequenza; 401/403/404 = chiave o modello sbagliati; altro = errore temporaneo
        wait = 600 if r.status_code == 429 else 21600 if r.status_code in (401, 403, 404) else 300
        _cooldown[p["name"]] = now + wait
        audit.log(p["name"], f"pausa={wait}s_http={r.status_code}", "sistema", "LLM_PAUSE")
        last = f"{p['name']}: HTTP {r.status_code} {r.text[:150]}"
    raise RuntimeError(last)


def reset() -> None:
    """Dimentica le pause (serve ai test)."""
    _cooldown.clear()
