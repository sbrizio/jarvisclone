"""Client Home Assistant (REST). Non decide niente: le regole stanno in policy/, l'esecuzione in actions.py."""
import os
from datetime import date, datetime, timedelta

import requests

from jarvis import settings

WEATHER_IT = {
    "clear-night": "sereno", "sunny": "sereno", "partlycloudy": "parzialmente nuvoloso", "cloudy": "nuvoloso",
    "fog": "nebbia", "rainy": "pioggia", "pouring": "pioggia forte", "lightning": "temporale",
    "lightning-rainy": "temporale con pioggia", "snowy": "neve", "snowy-rainy": "pioggia mista a neve",
    "hail": "grandine", "windy": "ventoso", "windy-variant": "ventoso e nuvoloso", "exceptional": "condizioni eccezionali",
}
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


def _url(path: str) -> str:
    return f"{settings.get().ha_url}{path}"


def _headers() -> dict:
    return {"Authorization": f"Bearer {os.environ['HA_TOKEN']}"}


def get_state(entity_id: str) -> dict:
    r = requests.get(_url(f"/api/states/{entity_id}"), headers=_headers(), timeout=5)
    r.raise_for_status()
    return r.json()


def all_states() -> dict[str, dict]:
    r = requests.get(_url("/api/states"), headers=_headers(), timeout=10)
    r.raise_for_status()
    return {s["entity_id"]: s for s in r.json()}


def call_service(domain: str, service: str, entity_id: str, data: dict | None = None) -> None:
    r = requests.post(_url(f"/api/services/{domain}/{service}"), headers=_headers(),
                      json={"entity_id": entity_id, **(data or {})}, timeout=10)
    r.raise_for_status()


def weather(entity_id: str, today: date | None = None) -> dict:
    """Meteo: condizioni attuali + previsioni dei prossimi 4 giorni (in HA le previsioni non sono nello stato,
    vanno chieste con weather.get_forecasts). Solo lettura."""
    s = get_state(entity_id)
    a = s.get("attributes") or {}
    now = WEATHER_IT.get(s.get("state"), s.get("state"))
    out = {"state": now, "adesso": f"{now}, {a.get('temperature')}°, umidità {a.get('humidity')}%, "
                                   f"vento {a.get('wind_speed')} km/h"}
    try:
        r = requests.post(_url("/api/services/weather/get_forecasts?return_response"), headers=_headers(),
                          json={"entity_id": entity_id, "type": "daily"}, timeout=10)
        r.raise_for_status()
        fc = ((r.json().get("service_response") or {}).get(entity_id) or {}).get("forecast") or []
        today, days = today or date.today(), []
        for f in fc:
            d = datetime.fromisoformat(f["datetime"]).astimezone().date()
            if d < today:
                continue
            name = "oggi" if d == today else "domani" if d == today + timedelta(days=1) else GIORNI[d.weekday()]
            rain = f"pioggia {f.get('precipitation', 0)} mm"
            if f.get("precipitation_probability") is not None:
                rain += f" ({f['precipitation_probability']}%)"
            days.append(f"{name} {d.day}/{d.month}: {WEATHER_IT.get(f.get('condition'), f.get('condition'))}, "
                        f"max {f.get('temperature')}°, min {f.get('templow')}°, {rain}")
            if len(days) == 4:
                break
        out["previsioni"] = days or "non disponibili"
    except (requests.RequestException, ValueError, KeyError) as e:
        out["previsioni"] = f"non disponibili ({str(e)[:80]})"
    return out


def catalog(risk_table: dict[str, str], allowed: dict[str, set]) -> list[dict]:
    """Entità elencate con nome, stato, rischio e azioni consentite (per Mark LV e, nella fase 1, per il prompt)."""
    states = all_states()
    out = []
    for eid, risk in risk_table.items():
        s = states.get(eid) or {}
        out.append({
            "id": eid,
            "name": (s.get("attributes") or {}).get("friendly_name", eid),
            "state": s.get("state", "sconosciuto"),
            "risk": risk,
            "actions": sorted(allowed.get(eid.split(".")[0], [])),
        })
    return out


def wake(mac: str) -> None:
    """Pacchetto Wake on LAN mandato da Home Assistant (servizio wake_on_lan.send_magic_packet)."""
    r = requests.post(_url("/api/services/wake_on_lan/send_magic_packet"), headers=_headers(), json={"mac": mac},
                      timeout=10)
    r.raise_for_status()


def notify(service: str, title: str, message: str, data: dict | None = None) -> None:
    """notify.<service> dell'app Home Assistant (es. la notifica che avvia un Comando rapido sull'iPhone)."""
    r = requests.post(_url(f"/api/services/notify/{service}"), headers=_headers(),
                      json={"title": title, "message": message, **({"data": data} if data else {})}, timeout=10)
    r.raise_for_status()
