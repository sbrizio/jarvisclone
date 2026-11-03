"""Router LLM con servizi finti: rotazione, pause su 429/401/rete, visione, chiavi mancanti."""
import time

import pytest
import requests

from jarvis import llm
from tests.conftest import FakeResponse

OK = {"choices": [{"message": {"role": "assistant", "content": "ciao"}}], "usage": {"total_tokens": 7}}


class FakeHTTP:
    RequestException = requests.RequestException

    def __init__(self, answers):
        self.answers, self.calls = answers, []   # answers: base_url -> FakeResponse o eccezione

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        a = self.answers[url.split("/v1")[0]]
        if isinstance(a, Exception):
            raise a
        return a


@pytest.fixture
def http(monkeypatch):
    def make(primo, secondo=FakeResponse(200, OK)):
        fake = FakeHTTP({"https://primo.test": primo, "https://secondo.test": secondo})
        monkeypatch.setattr(llm, "requests", fake)
        return fake
    return make


def test_solo_servizi_con_chiave():
    assert [p["name"] for p in llm.providers()] == ["primo", "secondo"]


def test_risponde_il_primo(http):
    fake = http(FakeResponse(200, OK))
    name, msg, usage = llm.chat([{"role": "user", "content": "x"}])
    assert (name, msg["content"], usage["total_tokens"]) == ("primo", "ciao", 7)
    call = fake.calls[0]
    assert call["url"] == "https://primo.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer a"
    assert "tools" not in call["json"]


def test_strumenti(http):
    fake = http(FakeResponse(200, OK))
    llm.chat([], tools=[{"type": "function"}])
    assert fake.calls[0]["json"]["tool_choice"] == "auto"


@pytest.mark.parametrize("answer,pause", [
    (FakeResponse(429, {}), 600),
    (FakeResponse(401, {}), 21600),
    (FakeResponse(404, {}), 21600),
    (FakeResponse(500, {}), 300),
    (FakeResponse(200, ValueError("json rotto")), 300),
    (requests.ConnectionError("giù"), 300),
])
def test_rotazione_e_pause(http, answer, pause):
    fake = http(answer)
    t0 = time.time()
    name, _, _ = llm.chat([])
    assert name == "secondo"
    assert pause - 2 <= llm._cooldown["primo"] - t0 <= pause + 2
    # alla chiamata dopo il primo è in pausa e non viene nemmeno chiamato
    fake.calls.clear()
    llm.chat([])
    assert [c["url"] for c in fake.calls] == ["https://secondo.test/v1/chat/completions"]
    assert llm.status()["primo"].startswith("in pausa")
    assert llm.status()["secondo"] == "pronto"


def test_tutti_giu(http):
    http(FakeResponse(429, {}), FakeResponse(503, {}, text="sovraccarico"))
    with pytest.raises(RuntimeError, match="secondo: HTTP 503 sovraccarico"):
        llm.chat([])


def test_visione_salta_chi_non_vede(http):
    fake = http(FakeResponse(200, OK))
    name, _, _ = llm.chat([], need_vision=True)
    assert name == "secondo"
    assert len(fake.calls) == 1


def test_nessun_servizio(monkeypatch):
    monkeypatch.delenv("FAKE_KEY_A")
    monkeypatch.delenv("FAKE_KEY_B")
    with pytest.raises(RuntimeError, match="nessun servizio configurato"):
        llm.chat([])
