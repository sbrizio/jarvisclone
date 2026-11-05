"""Scala dei modelli Live e registro della quota. Nel registro non finiscono mai chiave né testo."""
import json
from pathlib import Path

import pytest

from jarvis import settings
from jarvis.voice import usage
from jarvis.voice.live_models import GONE_PAUSE, QUOTA_PAUSE, LiveLadder, kind_of

ROOT = Path(__file__).resolve().parent.parent
KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuvw"
HEARD = "Stefano ha detto confermo il riavvio di nodo1"


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


@pytest.fixture
def ladder():
    return LiveLadder(["a", "b"], clock=Clock())


def rows(root):
    p = root / "state" / "voice_usage.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()]


# ---------------- scala ----------------

def test_modelli_veri_in_ordine():
    assert settings.load(ROOT).config["voice"]["live_models"] == ["gemini-3.8-live", "gemini-3.1-flash-live-preview"]


def test_modelli_dalla_configurazione():
    assert LiveLadder().pick() == "modello-a"


@pytest.mark.parametrize("err,kind", [
    ("429 RESOURCE_EXHAUSTED", "quota"),
    ("You exceeded your current quota", "quota"),
    ("404 model not found", "gone"),
    ("403 PERMISSION_DENIED", "gone"),
    ("model is not supported for bidiGenerateContent", "gone"),
    ("API key not valid. Please pass a valid API key.", None),
    ("403 PERMISSION_DENIED: API key expired", None),
    ("TimeoutError: timed out", None),
    ("getaddrinfo failed", None),
    ("503 UNAVAILABLE", None),
    ("connessione chiusa alla riga 14290", None),
])
def test_classi_di_errore(err, kind):
    assert kind_of(err) == kind


def test_quota_passa_al_gradino_dopo_per_5_minuti(ladder):
    assert ladder.pick() == "a"
    assert ladder.note_failure("a", "429 RESOURCE_EXHAUSTED") is True
    assert ladder.pick() == "b"
    assert ladder.paused() == {"a": QUOTA_PAUSE}


def test_retry_delay_di_google_lungo_si_rispetta(ladder):
    ladder.note_failure("a", "429 RESOURCE_EXHAUSTED {'retryDelay': '51832s'}")
    assert ladder.paused() == {"a": 51832}


def test_retry_delay_corto_non_accorcia_la_pausa(ladder):
    ladder.note_failure("a", '429 {"retryDelay": "12s"}')
    assert ladder.paused() == {"a": QUOTA_PAUSE}


def test_modello_sparito_6_ore(ladder):
    ladder.note_failure("a", "404 not found")
    assert ladder.paused() == {"a": GONE_PAUSE}


@pytest.mark.parametrize("err", ["TimeoutError", "API key not valid", "503 UNAVAILABLE"])
def test_rete_o_chiave_non_muovono_la_scala(ladder, err):
    assert ladder.note_failure("a", err) is False
    assert ladder.pick() == "a" and ladder.paused() == {}


def test_tutti_in_pausa_si_passa_alla_riserva_poi_si_torna(ladder):
    ladder.note_failure("a", "429")
    ladder.note_failure("b", "429")
    assert ladder.pick() is None
    ladder.clock.t += QUOTA_PAUSE
    assert ladder.pick() == "a" and ladder.paused() == {}


# ---------------- registro ----------------

def test_riga_di_sessione_senza_errore(jroot):
    usage.record("gemini-3.8-live", 62.34)
    r = rows(jroot)[0]
    assert set(r) == {"ora", "modello", "durata_s", "errore"}
    assert (r["modello"], r["durata_s"], r["errore"]) == ("gemini-3.8-live", 62.3, None)


def test_campi_dell_errore(jroot):
    usage.record("models/gemini-3.8-live", 5, "429 RESOURCE_EXHAUSTED GenerateRequestsPerDay {'retryDelay': '51832s'}")
    r = rows(jroot)[0]
    assert r["modello"] == "gemini-3.8-live"
    assert {k: r["errore"][k] for k in ("tipo", "codice", "limite", "attesa_s")} == \
        {"tipo": "quota", "codice": 429, "limite": "giorno", "attesa_s": 51832}


def test_codice_dall_eccezione(jroot):
    class ApiError(Exception):
        code = 404

    usage.record("m", 1, ApiError("modello"))
    e = rows(jroot)[0]["errore"]
    assert (e["tipo"], e["codice"], e["classe"], e["forma"]) == ("altro", 404, "ApiError", "a")


@pytest.mark.parametrize("err", [
    f"429 quota superata per la chiave {KEY}",
    f"wss://generativelanguage.googleapis.com/ws?key={KEY} rifiutato",
    f"API key not valid: {KEY}",
    f"404 not found: '{HEARD}'",
    f"1011 errore interno, ultimo turno: {HEARD}",
    Exception(f"{KEY} {HEARD}"),
    f"retryDelay: '30s' {KEY}",
])
def test_nel_registro_mai_chiave_ne_testo(jroot, err):
    usage.record("gemini-3.8-live", 3, err)
    raw = (jroot / "state" / "voice_usage.jsonl").read_text()
    assert KEY not in raw and "AIza" not in raw
    for word in ("Stefano", "confermo", "nodo1", "riavvio", "wss", "chiave", "quota superata"):
        assert word not in raw


@pytest.mark.parametrize("model", [KEY + "x" * 60, HEARD, "gemini?key=" + KEY, "a\n{\"finto\": 1}"])
def test_anche_il_nome_del_modello_e_controllato(jroot, model):
    usage.record(model, 1)
    raw = (jroot / "state" / "voice_usage.jsonl").read_text()
    assert raw.count("\n") == 1 and json.loads(raw)["modello"] == "sconosciuto"


def test_campo_code_con_del_testo_non_finisce_nel_registro(jroot):
    class ApiError(Exception):
        code = f"{KEY} {HEARD}"

    usage.record("m", 1, ApiError("errore"))
    raw = (jroot / "state" / "voice_usage.jsonl").read_text()
    assert KEY not in raw and "Stefano" not in raw and rows(jroot)[0]["errore"]["codice"] is None


def test_ogni_valore_ha_una_forma_fissa(jroot):
    usage.record("m", 1, f"429 PerMinute {KEY}")
    e = rows(jroot)[0]["errore"]
    assert set(e) == {"tipo", "codice", "limite", "attesa_s", "classe", "forma"}
    assert e["tipo"] in ("quota", "gone", "altro") and e["limite"] in ("giorno", "minuto", None)
    assert isinstance(e["codice"], int) or e["codice"] is None


def test_registro_non_scrivibile_non_ferma_la_voce(jroot):
    (jroot / "state").rmdir()
    usage.record("m", 1)
