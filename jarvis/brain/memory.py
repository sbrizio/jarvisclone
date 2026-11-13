# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (memory/memory_manager.py: search_memory, _score, indice delle chiavi). Modifiche: categorie della casa e del lab,
# nel prompt solo i titoli, niente segreti e niente parola di conferma nelle note.
"""Memoria a lungo termine: note in state/memory.json. Al modello va solo la nota pertinente, cercata quando serve."""
import json
import os
import re
import threading
import time

from jarvis import audit, settings
from jarvis.policy import phrases
from jarvis.policy.redact import redact

CATEGORIES = ("casa", "lab", "problemi", "preferenze", "note", "esiti")
MAX_VALUE = 380
MAX_TOTAL = 200_000          # guardia contro un errore che scrive a ciclo, non un limite d'uso
INDEX_CHARS = 420
_KEY = re.compile(r"[\w àèéìòù-]{1,40}")
# Testo di un comando: operatori della shell, opzioni (-x, --xyz) o programmi che cambiano il sistema. Mai in memoria.
_COMMAND = re.compile(r"&&|\|\||\$\(|`|(^|\s)--?[a-z]|\b(sudo|systemctl|apt-get|apt|rm|chmod|chown|curl|wget|pkill|kill"
                      r"|qm|pct|dd|mkfs)\b|(^|\s)/(usr|etc|bin|sbin|opt|var|home|root)/", re.I)
RECENT_LINES = 6
RECENT_CHARS = 120
_lock = threading.Lock()


def _path():
    return settings.get().state_dir / "memory.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def remember(category: str, key: str, value: str) -> dict:
    category, key, value = str(category).lower(), str(key).strip(), str(value).strip()
    if category not in CATEGORIES:
        return {"status": "error", "detail": f"categoria: {', '.join(CATEGORIES)}"}
    if not _KEY.fullmatch(key) or not value:
        return {"status": "error", "detail": "titolo o contenuto non validi"}
    text = f"{key} {value}"
    if redact(text) != text:
        return {"status": "denied", "detail": "Nelle note non si salvano segreti."}
    if phrases.YES.search(text):        # i titoli finiscono nel prompt, che non deve mai contenere quella parola
        return {"status": "denied", "detail": "Questa parola non si salva nelle note."}
    if _COMMAND.search(text):
        return {"status": "denied", "detail": "Nelle note non si salvano testi di comandi: descrivi il fatto a parole."}
    with _lock:
        data = _load()
        data.setdefault(category, {})[key] = {"value": value[:MAX_VALUE], "updated": time.strftime("%Y-%m-%d %H:%M")}
        body = json.dumps(data, ensure_ascii=False, indent=1)
        if len(body) > MAX_TOTAL:
            return {"status": "error", "detail": "Memoria piena."}
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(body)
        os.replace(tmp, _path())        # mai un file a metà
    return {"status": "ok"}


def search(query: str, limit: int = 5) -> dict:
    words = [w for w in re.split(r"\W+", str(query).lower()) if len(w) > 1]
    rows = []
    for cat, items in _load().items():
        for key, entry in items.items():
            title, value = key.lower(), entry["value"].lower()
            score = sum(10 if w == title else 6 if w in title else 3 if w in value else 0 for w in words)
            if score or not words:
                rows.append((score, entry.get("updated", ""), cat, key, entry["value"]))
    rows.sort(key=lambda r: (-r[0], r[1]), reverse=False)
    return {"status": "ok", "state": [f"{c}/{k}: {v}" for _, _, c, k, v in rows[:limit]] or "Niente in memoria."}


def summary() -> str:
    """Per l'inizio di ogni sessione: le note più recenti con il testo, poi i titoli delle altre."""
    rows = sorted(((e.get("updated", ""), c, k, e["value"]) for c, items in _load().items() for k, e in items.items()),
                  reverse=True)
    recent = [f"{c}/{k}: {v[:RECENT_CHARS]}" for _, c, k, v in rows[:RECENT_LINES]]
    others = index(skip={k for _, _, k, _ in rows[:RECENT_LINES]})
    return "\n".join(recent + ([f"Altre note: {others}"] if others else []))


def index(skip: set | None = None) -> str:
    """Solo i titoli, i più recenti per primi: il modello deve sapere che una nota esiste per cercarla."""
    rows = sorted(((e.get("updated", ""), k) for items in _load().values() for k, e in items.items()
                   if k not in (skip or ())), reverse=True)
    names, used = [], 0
    for _, key in rows:
        if used + len(key) + 2 > INDEX_CHARS:
            break
        names.append(key)
        used += len(key) + 2
    return ", ".join(names)


def _write(data: dict) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, _path())


def forget(category: str = "", key: str = "", by: str = "voce") -> dict:
    """Strumento dimentica e dashboard. Senza categoria cerca il titolo in tutte; due note con lo stesso titolo:
    va detta la categoria."""
    category, key = str(category or "").lower().strip(), str(key or "").strip()
    with _lock:
        data = _load()
        hits = [c for c, items in data.items() if key in items and (not category or c == category)]
        if len(hits) != 1:
            detail = "nessuna nota con questo titolo" if not hits else f"titolo in più categorie: {', '.join(hits)}"
            return {"status": "error", "detail": detail}
        del data[hits[0]][key]
        if not data[hits[0]]:
            del data[hits[0]]
        _write(data)
    audit.log(f"nota:{hits[0]}", "dimentica", by, "FORGOTTEN")
    return {"status": "ok", "entity": f"nota {hits[0]}/{key}", "action": "dimentica"}


def all_notes() -> list[dict]:
    """Per la dashboard: tutto quello che Jarvis sa, dal più recente."""
    rows = [{"categoria": c, "titolo": k, "testo": e["value"], "aggiornata": e.get("updated", "")}
            for c, items in _load().items() for k, e in items.items()]
    return sorted(rows, key=lambda r: r["aggiornata"], reverse=True)
