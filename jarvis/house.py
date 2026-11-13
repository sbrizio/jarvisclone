"""Mappa della casa (config/casa.yaml): stanze, postazioni, scene. Più le scene salvate a voce (state/scenes.json).

Una scena è solo un elenco di richieste: ognuna passa da actions.request_action, quindi da rules e dalle conferme.
Una scena non può fare niente che la stessa richiesta fatta a mano non potrebbe fare.
"""
import json
import os
import re
import threading

import yaml

from jarvis import audit, settings
from jarvis.policy import rules

_lock = threading.Lock()
ACTIVE = {"postazione": None}      # postazione attiva: il computer su cui aprire programmi (blocco 5)
MAX_SCENES = 40
MAX_STEPS = 20
_NAME = re.compile(r"[a-z0-9 àèéìòù_-]{1,30}")


def load() -> dict:
    try:
        data = yaml.safe_load((settings.get().config_dir / "casa.yaml").read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {"stanze": {}, "postazioni": {}, "scene": {}}
    return {k: data.get(k) or {} for k in ("stanze", "postazioni", "scene")}


def _saved_path():
    return settings.get().state_dir / "scenes.json"


def saved() -> dict:
    try:
        data = json.loads(_saved_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def scenes() -> dict:
    """Scene e postazioni in un solo elenco {nome: azioni}. Quelle di casa.yaml vincono su quelle salvate."""
    house = load()
    out = {n: s.get("azioni") or [] for n, s in saved().items()}
    out.update({n: s.get("azioni") or [] for n, s in house["scene"].items()})
    out.update({n: p.get("attiva") or [] for n, p in house["postazioni"].items()})
    return out


def entities() -> list[str]:
    """Tutti gli id citati nella mappa (per controllare che stiano in entities.yaml)."""
    house = load()
    ids = [e for room in house["stanze"].values() for group in room.values() for e in (group or [])]
    ids += [step.get("entity") for steps in scenes().values() for step in steps]
    return ids


def describe() -> str:
    """Testo compatto per il prompt."""
    house = load()
    rows = []
    for name, room in house["stanze"].items():
        parts = [f"{k}: {', '.join(v)}" for k, v in room.items() if v]
        rows.append(f"- {name}: {'; '.join(parts)}")
    for name, p in house["postazioni"].items():
        pc = p.get("computer") or {}
        rows.append(f"- postazione {name} (stanza {p.get('stanza', '?')}, computer {pc.get('nome', '?')} "
                    f"{pc.get('sistema', '')} {pc.get('indirizzo', '')}); frasi: {', '.join(p.get('frasi') or [])}")
    named = {**{n: s.get("frasi") or [] for n, s in saved().items()},
             **{n: s.get("frasi") or [] for n, s in house["scene"].items()}}
    for name, phrases in named.items():
        rows.append(f"- scena {name}" + (f"; frasi: {', '.join(phrases)}" if phrases else ""))
    if ACTIVE["postazione"]:
        rows.append(f"Postazione attiva adesso: {ACTIVE['postazione']}")
    return "\n".join(rows) or "Nessuna mappa della casa."


def steps_of(name: str) -> list[dict] | None:
    name = str(name or "").strip().lower()
    return scenes().get(name)


def mark_active(name: str) -> None:
    if name in load()["postazioni"]:
        ACTIVE["postazione"] = name


def parse_steps(text: str) -> list[dict] | str:
    """"light.x turn_on 60; media_player.y media_play" -> passi. Errore = stringa con il motivo."""
    steps = []
    for part in [p.strip() for p in str(text or "").split(";") if p.strip()][:MAX_STEPS + 1]:
        bits = part.split()
        if len(bits) not in (2, 3):
            return f"passo non valido: {part[:40]}"
        step = {"entity": bits[0], "azione": bits[1]}
        if len(bits) == 3:
            if not bits[2].isdigit():
                return f"luminosità non valida: {part[:40]}"
            step["luminosita"] = int(bits[2])
        if rules.decide(step["entity"], step["azione"]) == "deny":
            return f"non consentito: {step['entity']} {step['azione']}"
        steps.append(step)
    if not steps or len(steps) > MAX_STEPS:
        return f"da 1 a {MAX_STEPS} passi"
    return steps


def save_scene(name: str, phrases: str, text: str, by: str) -> dict:
    """Scena chiesta da Stefano: si salva e basta, non esegue niente."""
    name = " ".join(str(name or "").lower().split())
    if not _NAME.fullmatch(name):
        return {"status": "error", "detail": "nome della scena: lettere e numeri, al massimo 30"}
    if name in load()["postazioni"] or name in load()["scene"]:
        return {"status": "error", "detail": "c'è già in casa.yaml: si cambia lì"}
    steps = parse_steps(text)
    if isinstance(steps, str):
        return {"status": "error", "detail": steps}
    with _lock:
        data = saved()
        if name not in data and len(data) >= MAX_SCENES:
            return {"status": "error", "detail": "troppe scene salvate"}
        data[name] = {"frasi": [p.strip()[:60] for p in str(phrases or "").split(";") if p.strip()][:5], "azioni": steps}
        path = _saved_path()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        os.replace(tmp, path)
    audit.log(f"scena:{name.replace(' ', '_')}", "salva", by, "SAVED")
    return {"status": "ok", "entity": f"scena {name}", "action": "salva", "state": f"{len(steps)} azioni"}
