"""Dati dei pannelli dell'HUD. Solo letture: stato dei server dall'agente, sensori da Home Assistant.

I controlli periodici dell'HUD non vanno nel registro delle azioni: lo riempirebbero. Nessuno strumento del modello
passa da qui.
"""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from jarvis import ha, ops, settings, shell
from jarvis.memory import recent
from jarvis.policy import confirmations, rules
from jarvis.voice import usage

CACHE_SECONDS = 45
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "data": None}
voice = {"awake": False, "engine": None, "model": None, "paused": {}}   # lo aggiorna hub.send_all dal bus


def parse_status(text: str) -> dict:
    """L'uscita di `status` dell'agente. Quello che non si riconosce resta None: il pannello mostra un trattino."""
    disk = re.search(r"disco /: (\S+) usati su (\S+) \((\d+)%\)", text)
    ram = re.search(r"RAM: (\d+) MB usati su (\d+) MB", text)
    up = re.search(r"^up (.+)$", text, re.M)
    return {"uptime": up.group(1) if up else None,
            "disk": f"{disk.group(1)} / {disk.group(2)}" if disk else None,
            "disk_pct": int(disk.group(3)) if disk else None,
            "ram": f"{int(ram.group(1)) / 1024:.1f} / {int(ram.group(2)) / 1024:.1f} GB" if ram else None,
            "ram_pct": round(int(ram.group(1)) * 100 / int(ram.group(2))) if ram and int(ram.group(2)) else None}


def _host(name: str) -> dict:
    ok, out = ops._ssh(name, "status", timeout=12)
    return {"name": name, "online": ok, **(parse_status(out) if ok else {})}


def _house() -> dict:
    states = ha.all_states()
    known = rules.risk_table()

    def value(eid):
        s = states.get(eid) if eid in known else None
        return s.get("state") if s and s.get("state") not in ("unavailable", "unknown") else None

    weather = next((states[e] for e in known if e.startswith("weather.") and e in states), None) or {}
    attrs = weather.get("attributes") or {}
    return {"ok": True, "states": states,
            "lights_on": sum(value(e) == "on" for e in known if e.startswith("light.")),
            "lights": sum(e.startswith("light.") for e in known),
            "room": value("sensor.homelab_sensore_temperatura_temperatura_stanza"),
            "weather": ha.WEATHER_IT.get(weather.get("state"), weather.get("state")),
            "outside": attrs.get("temperature"),
            "nas": {"power": value("switch.nas"), "cpu": value("sensor.nas_cpu_load"),
                    "temp": value("sensor.nas_temperatura")}}


def _infra() -> dict:
    hosts = settings.get().hosts
    names = [n for n, h in hosts.items() if "status" in (h.get("ops") or [])]
    with ThreadPoolExecutor(max_workers=max(1, len(names) + 1)) as pool:
        house = pool.submit(_house)
        rows = list(pool.map(_host, names))
    try:
        home = house.result()
    except Exception as e:                  # HA spento non deve spegnere i pannelli dei server
        home = {"ok": False, "states": {}, "error": type(e).__name__, "nas": {}}
    states = home.pop("states")
    for r in rows:
        r["cpu"] = (states.get(f"sensor.{r['name']}_cpu_usage") or {}).get("state")
    return {"nodes": [r for r in rows if hosts[r["name"]].get("node")],
            "guests": [r for r in rows if not hosts[r["name"]].get("node")],
            "nas": home.pop("nas"), "ha": home}


def infra() -> dict:
    """Una sola raccolta alla volta, e al massimo ogni CACHE_SECONDS, anche con più schermi aperti."""
    with _lock:
        if _cache["data"] is None or time.time() - _cache["at"] >= CACHE_SECONDS:
            _cache.update(data=_infra(), at=time.time())
        return _cache["data"]


def snapshot() -> dict:
    return {**infra(), "voice": voice, "quota": {**usage.today(), "settimana": usage.week()}, "pending": confirmations.list_pending(),
            "root_sessions": shell.list_sessions(), "terminal": list(shell.TERMINAL),
            "recent": [{"ts": time.strftime("%H:%M:%S", time.localtime(t)), "type": k, "text": x}
                       for t, k, x in recent()][-30:]}
