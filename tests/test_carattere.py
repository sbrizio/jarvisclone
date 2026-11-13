"""Carattere: profilo di Stefano nel prompt, riassunto di fine sessione, frasi raccolte dalla sessione vocale."""
import asyncio
import json
from pathlib import Path

import pytest

from jarvis import llm
from jarvis.brain import memory, recap
from jarvis.voice import prompt
from tests.conftest import DASHBOARD_KEY
from tests.test_voice_live import FakeSession, content, until
from tests.test_voice_session import scene, wake

ROOT = Path(__file__).resolve().parent.parent


def write_profile(jroot, text):
    (jroot / "config" / "profilo.md").write_text(text)


# ---------------- profilo ----------------

def test_profilo_vero_compilato_senza_esempi(monkeypatch, jroot):
    write_profile(jroot, (ROOT / "config" / "profilo.md").read_text())
    text = prompt.profile()
    assert "del tu" in text and "Esempio" not in text and "Bozza" not in text   # i commenti non arrivano
    assert text in prompt.build()


def test_profilo_mancante(jroot):
    assert prompt.profile() == "Nessun profilo."


def test_profilo_compilato_senza_commenti(jroot):
    write_profile(jroot, "# Profilo\n<!-- esempio da non leggere -->\n## Chi è\nStefano, sistemista.\n"
                         "## Come vuole essere trattato\nDammi del tu.\n<!-- commento aperto")
    text = prompt.profile()
    assert "Stefano, sistemista." in text and "Dammi del tu." in text
    assert "esempio" not in text and "commento" not in text
    built = prompt.build()
    assert "PROFILO DI Stefano" in built and "Stefano, sistemista." in built


def test_profilo_passa_da_redact_e_non_porta_la_parola(jroot):
    write_profile(jroot, f"## Chi è\nla mia password=Sup3rS3gret0, chiave {DASHBOARD_KEY}. Dico sempre confermo.\n")
    text = prompt.profile()
    assert "Sup3rS3gret0" not in text and DASHBOARD_KEY not in text
    assert "confermo" not in text.lower() and "confermo" not in prompt.build().lower()


def test_profilo_al_massimo_1500_caratteri(jroot):
    write_profile(jroot, "## Chi è\n" + "parola " * 1000)
    assert len(prompt.profile()) == prompt.PROFILE_CHARS


def test_profilo_vero_sotto_1500_e_con_le_sezioni(jroot):
    text = (ROOT / "config" / "profilo.md").read_text()
    write_profile(jroot, text)
    assert len(prompt.profile()) < 1500                   # quello che arriva al modello, senza commenti
    for section in ("Chi è", "Casa e homelab", "Interessi", "Come vuole essere trattato", "Cose da non dire mai"):
        assert f"## {section}" in text


# ---------------- riassunto di fine sessione ----------------

class Chat:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, messages, **kw):
        self.calls.append(messages)
        if isinstance(self.answer, Exception):
            raise self.answer
        return "x", {"content": self.answer}, {}


LINES = [("stefano", "Ciao Jarvis"), ("jarvis", "Ciao."), ("stefano", "Da adesso dammi del tu, sempre."),
         ("jarvis", "D'accordo.")]


def test_salva_solo_fatti_validi(monkeypatch):
    facts = [{"categoria": "preferenze", "titolo": "tono", "testo": "vuole il tu"},
             {"categoria": "segreti", "titolo": "x", "testo": "y"},                       # categoria non prevista
             {"categoria": "note", "titolo": "wifi", "testo": "password=Sup3rS3gret0"},  # segreto
             {"categoria": "lab", "titolo": "ncpa", "testo": "si riavvia con systemctl restart ncpa"},  # comando
             {"categoria": "esiti", "titolo": "luce fuori", "testo": "accesa senza problemi"}]
    monkeypatch.setattr(llm, "chat", Chat("```json\n" + json.dumps(facts) + "\n```"))
    saved = recap.save(LINES)
    assert saved == [{"categoria": "preferenze", "titolo": "tono"}]               # al massimo 3, e solo i validi
    assert memory.search("tono")["state"] == ["preferenze/tono: vuole il tu"]


def test_al_massimo_tre(monkeypatch):
    facts = [{"categoria": "note", "titolo": f"fatto {i}", "testo": "x"} for i in range(5)]
    monkeypatch.setattr(llm, "chat", Chat(json.dumps(facts)))
    assert len(recap.save(LINES)) == recap.MAX_FACTS


def test_sessione_breve_non_chiama_nessuno(monkeypatch):
    chat = Chat("[]")
    monkeypatch.setattr(llm, "chat", chat)
    assert recap.save([("stefano", "ciao"), ("jarvis", "ciao")]) == []
    assert chat.calls == []


def test_segreti_tolti_prima_di_uscire(monkeypatch):
    chat = Chat("[]")
    monkeypatch.setattr(llm, "chat", chat)
    recap.save([("stefano", f"la chiave è {DASHBOARD_KEY}"), ("stefano", "password=Sup3rS3gret0")])
    sent = chat.calls[0][1]["content"]
    assert DASHBOARD_KEY not in sent and "Sup3rS3gret0" not in sent


@pytest.mark.parametrize("answer", ["non è json", "{\"categoria\": \"note\"}", RuntimeError("tutti in pausa")])
def test_risposte_strane_non_salvano_niente(monkeypatch, answer, jroot):
    monkeypatch.setattr(llm, "chat", Chat(answer))
    assert recap.save(LINES) == []
    assert not (jroot / "state" / "memory.json").exists()


# ---------------- la sessione raccoglie le frasi e salva quando dorme ----------------

def test_a_fine_sessione_il_riassunto_riceve_le_frasi(monkeypatch):
    got = []
    monkeypatch.setattr(recap, "save", lambda lines: got.append(lines) or [])
    s = FakeSession()

    async def fn(rig):
        await wake(rig)
        s.push(content(heard="dammi del"), content(heard=" tu"), content(said="D'accordo."), content(turn=True))
        await until(lambda: len(rig.s._said) == 2)
        rig.ws.ctl('{"type":"sleep"}')
        await until(lambda: got)

    scene(fn, s)
    assert got == [[("stefano", "dammi del tu"), ("jarvis", "D'accordo.")]]


def test_sessione_muta_niente_riassunto(monkeypatch):
    got = []
    monkeypatch.setattr(recap, "save", lambda lines: got.append(lines) or [])

    async def fn(rig):
        await wake(rig)
        rig.ws.ctl('{"type":"sleep"}')
        await until(lambda: not rig.s.awake)
        await asyncio.sleep(0.05)

    scene(fn, FakeSession())
    assert got == []
