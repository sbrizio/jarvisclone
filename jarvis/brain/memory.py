# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (memory/memory_manager.py: search_memory, _score, indice delle chiavi). Modifiche: categorie della casa e del lab,
# nel prompt solo i titoli, niente segreti e niente parola di conferma nelle note.
"""Memoria a lungo termine: note in state/memory.json. Al modello va solo la nota pertinente, cercata quando serve."""
import json
import os
import re
import threading
import time

from jarvis import settings
from jarvis.policy import phrases
from jarvis.policy.redact import redact

CATEGORIES = ("casa", "lab", "problemi", "preferenze", "note")
MAX_VALUE = 380
MAX_TOTAL = 200_000          # guardia contro un errore che scrive a ciclo, non un limite d'uso
INDEX_CHARS = 420
_KEY = re.compile(r"[\w àèéìòù-]{1,40}")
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


def index() -> str:
    """Solo i titoli, i più recenti per primi: il modello deve sapere che una nota esiste per cercarla."""
    rows = sorted(((e.get("updated", ""), k) for items in _load().values() for k, e in items.items()), reverse=True)
    names, used = [], 0
    for _, key in rows:
        if used + len(key) + 2 > INDEX_CHARS:
            break
        names.append(key)
        used += len(key) + 2
    return ", ".join(names)
