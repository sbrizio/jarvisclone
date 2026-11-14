"""Registro della quota Live: state/voice_usage.jsonl, una riga per sessione.

Solo ora, modello, durata ed errore. Il messaggio di un'eccezione può contenere la chiave o ciò che è stato detto,
quindi non si salva MAI: dell'errore restano campi fissi ricavati dal codice, e la sua sagoma senza testo.
"""
import json
import logging
import re
import time

from jarvis import settings
from jarvis.voice.live_models import kind_of, retry_seconds

log = logging.getLogger("jarvis.usage")
_MODEL = re.compile(r"[a-z0-9][a-z0-9.-]{0,79}")
_CODE = re.compile(r"\b(400|401|403|404|429|500|503|504|1000|1001|1006|1007|1008|1011|1012|1013)\b")
_CLASS = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,60}")


def shape(text: str) -> str:
    """La sagoma di un messaggio: lettere -> a, cifre -> 9, la punteggiatura resta. Si vede com'è fatto, non cosa dice."""
    return re.sub(r"\s+", " ", re.sub(r"\d+", "9", re.sub(r"[^\W\d_]+", "a", text)))[:80]


def error_fields(err) -> dict:
    text = str(err)
    code = getattr(err, "code", None)
    m = _CODE.search(text)
    return {"tipo": kind_of(err) or "altro",
            "codice": code if isinstance(code, int) else int(m.group(1)) if m else None,
            "limite": "giorno" if "PerDay" in text else "minuto" if "PerMinute" in text else None,
            "attesa_s": retry_seconds(err),
            "classe": name if _CLASS.fullmatch(name := type(err).__name__) else "Eccezione",
            "forma": shape(text)}


def _rows() -> list[dict]:
    """Le righe leggibili: una riga rovinata (scrittura interrotta) non deve nascondere tutte le altre."""
    rows = []
    try:
        with open(settings.get().state_dir / "voice_usage.jsonl") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict):
                    rows.append(r)
    except OSError:
        pass
    return rows


def _minutes(rows: list[dict]) -> float:
    return round(sum(r.get("durata_s") or 0 for r in rows) / 60, 1)


def today() -> dict:
    """Per l'HUD: sessioni di oggi, minuti su Live e sessioni finite per quota."""
    day = time.strftime("%Y-%m-%d")
    rows = [r for r in _rows() if r.get("ora", "").startswith(day) and r.get("modello") != "veloce"]
    live = [r for r in rows if r.get("modello") != "riserva"]
    return {"sessions": len(rows), "live_minutes": _minutes(live),
            "quota_errors": sum((r.get("errore") or {}).get("tipo") == "quota" for r in rows)}


def week(now: float | None = None) -> dict:
    """Ultimi 7 giorni, per percorso: minuti e sessioni Live, minuti di riserva, comandi del percorso veloce
    (una riga per comando: durata = trascrizione, esecuzione e voce). Media dei minuti Live sui 7 giorni, oggi compreso."""
    now = time.time() if now is None else now
    days = [time.strftime("%Y-%m-%d", time.localtime(now - i * 86400)) for i in range(7)]
    by_day = {d: [] for d in days}
    for r in _rows():
        d = str(r.get("ora", ""))[:10]
        if d in by_day:
            by_day[d].append(r)
    out = []
    for d in days:
        rows = by_day[d]
        live = [r for r in rows if r.get("modello") not in ("riserva", "veloce")]
        quick = [r for r in rows if r.get("modello") == "veloce"]
        out.append({"giorno": d, "live_min": _minutes(live), "live_sessioni": len(live),
                    "riserva_min": _minutes([r for r in rows if r.get("modello") == "riserva"]),
                    "veloce_comandi": len(quick), "veloce_min": _minutes(quick)})
    return {"giorni": out, "media_live_min": round(sum(x["live_min"] for x in out) / 7, 1)}


def record(model: str, duration_s: float, err=None) -> None:
    """Una sessione finita. Un errore su questo registro non deve mai fermare la voce."""
    name = str(model).removeprefix("models/")
    row = {"ora": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "modello": name if _MODEL.fullmatch(name) else "sconosciuto",
           "durata_s": round(float(duration_s), 1),
           "errore": None if err is None else error_fields(err)}
    path = settings.get().state_dir / "voice_usage.jsonl"
    try:
        with open(path, "a") as f:
            f.write(json.dumps(row) + "\n")
    except OSError as e:
        log.error("registro della quota: %s", e)
