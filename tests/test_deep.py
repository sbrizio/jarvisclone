"""Strumento approfondisci: router llm con la fila deep_providers, redact prima di uscire, risposta come dato."""
from pathlib import Path

import yaml

from jarvis import llm, settings
from jarvis.brain import deep
from jarvis.voice import prompt
from tests.conftest import DASHBOARD_KEY, FakeResponse
from tests.test_llm import OK, FakeHTTP


class Chat:
    def __init__(self, result=("forte", {"content": "Riavvia il servizio."}, {})):
        self.result, self.calls = result, []

    def __call__(self, messages, **kw):
        self.calls.append((messages, kw))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_passa_dalla_fila_deep_e_torna_come_dato(monkeypatch):
    chat = Chat()
    monkeypatch.setattr(llm, "chat", chat)
    res = deep.ask("perché ncpa non parte?", "log: errore 13")
    assert res["status"] == "ok" and res["model"] == "forte"
    assert res["state"].startswith("<<<UNTRUSTED source=approfondisci>>>") and "Riavvia il servizio." in res["state"]
    messages, kw = chat.calls[0]
    assert kw["chain"] == "deep_providers"
    assert [m["role"] for m in messages] == ["system", "user"]        # niente allegati: solo il testo
    assert "errore 13" in messages[1]["content"]


def test_segreti_tolti_prima_di_uscire(monkeypatch):
    chat = Chat()
    monkeypatch.setattr(llm, "chat", chat)
    deep.ask(f"la chiave è {DASHBOARD_KEY}, password=Sup3rS3gret0", "Authorization: Bearer abcdefghijkl")
    sent = chat.calls[0][0][1]["content"]
    assert DASHBOARD_KEY not in sent and "Sup3rS3gret0" not in sent and "abcdefghijkl" not in sent
    assert "[SEGRETO]" in sent


def test_segreti_tolti_anche_dalla_risposta(monkeypatch):
    monkeypatch.setattr(llm, "chat", Chat(("forte", {"content": "usa password=Sup3rS3gret0"}, {})))
    assert "Sup3rS3gret0" not in deep.ask("x")["state"]


def test_domanda_vuota_non_esce(monkeypatch):
    chat = Chat()
    monkeypatch.setattr(llm, "chat", chat)
    assert deep.ask("   ")["status"] == "error" and chat.calls == []


def test_nessun_modello(monkeypatch):
    monkeypatch.setattr(llm, "chat", Chat(RuntimeError("tutti in pausa")))
    res = deep.ask("x")
    assert res["status"] == "error" and "tutti in pausa" in res["detail"]


def test_risposta_a_pezzi_dei_modelli_che_ragionano(monkeypatch):
    content = [{"type": "thinking", "thinking": [{"type": "text", "text": "penso"}]},
               {"type": "reasoning", "text": "ragiono"}, {"type": "text", "text": "391"}]
    monkeypatch.setattr(llm, "chat", Chat(("mistral", {"content": content}, {})))
    res = deep.ask("17*23?")
    assert "391" in res["state"] and "penso" not in res["state"] and "ragiono" not in res["state"]


def test_risposta_vuota(monkeypatch):
    for content in ("  ", None, [{"type": "thinking", "thinking": []}]):
        monkeypatch.setattr(llm, "chat", Chat(("forte", {"content": content}, {})))
        assert deep.ask("x") == {"status": "error", "detail": "forte: risposta vuota"}


def test_quota_finita_passa_al_successivo(monkeypatch, jroot):
    cfg = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    cfg["llm"]["deep_providers"] = [
        {"name": "forte", "base_url": "https://forte.test/v1", "key_env": "FAKE_KEY_A", "model": "m-forte"}]
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(cfg))
    settings.reset()
    assert [p["name"] for p in llm.providers("deep_providers")] == ["forte", "primo", "secondo"]
    assert [p["name"] for p in llm.providers()] == ["primo", "secondo"]
    fake = FakeHTTP({"https://forte.test": FakeResponse(429, {}), "https://primo.test": FakeResponse(200, OK)})
    monkeypatch.setattr(llm, "requests", fake)
    res = deep.ask("x")
    assert res["model"] == "primo"
    assert [c["json"]["model"] for c in fake.calls] == ["m-forte", "m-a"]


def test_prompt_dice_quando_usarlo(monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(Path(__file__).resolve().parent.parent))
    settings.reset()
    text = " ".join(prompt.build().split())
    assert "approfondisci solo per problemi tecnici difficili o ricerche complesse" in text
    assert "mai per comandi o azioni" in text
