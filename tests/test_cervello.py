"""Blocco 3 del v3: mappa della casa, scene, memoria (dimentica e dashboard), chat condivisa con la voce."""
import asyncio
import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from jarvis import house, settings
from jarvis.brain import chat, conversation, memory
from jarvis.policy import confirmations, rules
from jarvis.voice import prompt
from jarvis.web import app as webapp
from tests.conftest import DASHBOARD_KEY

ROOT = Path(__file__).resolve().parent.parent
H = {"X-Jarvis-Key": DASHBOARD_KEY}
CASA = {
    "stanze": {"studio": {"luci": ["light.prova"], "prese": ["switch.media"]}},
    "postazioni": {"scrivania": {"stanza": "studio", "frasi": ["mi metto al computer"],
                                 "computer": {"nome": "pc", "sistema": "windows", "indirizzo": "10.0.0.4"},
                                 "attiva": [{"entity": "light.prova", "azione": "turn_on"},
                                            {"entity": "switch.media", "azione": "turn_on"}]}},
    "scene": {"buio": {"frasi": ["spegni tutto"], "azioni": [{"entity": "light.prova", "azione": "turn_off"}]},
              "furba": {"azioni": [{"entity": "lock.porta", "azione": "unlock"}]}},
}


@pytest.fixture
def casa(jroot):
    (jroot / "config" / "casa.yaml").write_text(yaml.safe_dump(CASA))
    return jroot


@pytest.fixture
def client(fake_ha, casa):
    with TestClient(webapp.create_app()) as c:
        yield c


# ---------------- la mappa vera ----------------

def test_casa_vera_usa_solo_entita_elencate_e_azioni_consentite(monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(ROOT))
    settings.reset()
    table = rules.risk_table()
    assert all(e in table for e in house.entities()), [e for e in house.entities() if e not in table]
    for name, steps in house.scenes().items():
        for s in steps:
            assert rules.decide(s["entity"], s["azione"]) != "deny", (name, s)
    assert "scrivania" in house.load()["postazioni"]
    assert "192.168.1.4" in house.describe()


def test_mappa_nel_prompt(casa):
    text = prompt.build()
    assert "postazione scrivania" in text and "scena buio" in text and "mi metto al computer" in text
    assert "{casa}" not in text and "{conversazione}" not in text and "{stile}" not in text


def test_carattere_e_stile_per_canale(casa):
    voce, scritto = prompt.build("voce"), prompt.build("chat")
    assert "Niente elenchi" in voce and "Niente elenchi" not in scritto
    assert "solo a voce" in scritto and "dai del tu" in voce
    assert "UNA sola domanda breve" in voce


# ---------------- scene ----------------

def test_scena_ogni_passo_passa_dalle_regole(client, fake_ha, actions_log):
    res = client.post("/api/scene", json={"nome": "scrivania"}, headers=H).json()
    assert res["status"] == "partial" and "1 in attesa di conferma" in res["state"]
    posted = [c for c in fake_ha.calls if c[0] == "POST"]
    assert len(posted) == 1 and posted[0][2]["entity_id"] == "light.prova"          # la low parte subito
    assert [p["entity"] for p in confirmations.list_pending()] == ["switch.media"]    # la medium aspetta la voce
    assert house.ACTIVE["postazione"] == "scrivania"


def test_scena_non_puo_fare_cio_che_le_regole_negano(client, fake_ha, actions_log):
    res = client.post("/api/scene", json={"nome": "furba"}, headers=H).json()
    assert res["passi"][0]["status"] == "denied"
    assert not [c for c in fake_ha.calls if c[0] == "POST"]


def test_scena_sconosciuta(client):
    res = client.post("/api/scene", json={"nome": "festa"}, headers=H).json()
    assert res["status"] == "error" and "buio" in res["detail"]


def test_salva_scena_non_esegue_e_rifiuta_il_negato(casa, fake_ha):
    assert house.save_scene("film", "cinema", "light.prova turn_on 30", "voce")["status"] == "ok"
    assert not fake_ha.calls
    assert house.steps_of("film") == [{"entity": "light.prova", "azione": "turn_on", "luminosita": 30}]
    assert house.save_scene("x", "", "light.fuori turn_on", "voce")["status"] == "error"
    assert house.save_scene("x", "", "lock.porta unlock", "voce")["status"] == "error"
    assert house.save_scene("buio", "", "light.prova turn_on", "voce")["status"] == "error"   # casa.yaml vince
    assert house.save_scene("x", "", "light.prova turn_on abc", "voce")["status"] == "error"
    assert house.save_scene("x", "", "; ".join(["light.prova turn_on"] * 21), "voce")["status"] == "error"


def test_api_casa_mostra_mappa_e_stati(client):
    d = client.get("/api/house", headers=H).json()
    assert d["stati"]["light.prova"]["state"] == "off" and "buio" in d["scene"] and "scrivania" in d["scene"]
    assert client.get("/api/house").status_code == 401


# ---------------- memoria ----------------

def test_dimentica(jroot, actions_log):
    memory.remember("lab", "nas", "il nas si accende la sera")
    memory.remember("casa", "nas", "il nas sta in soffitta")
    assert "più categorie" in memory.forget("", "nas")["detail"]
    assert memory.forget("lab", "nas")["status"] == "ok"
    assert [n["titolo"] for n in memory.all_notes()] == ["nas"] and memory.all_notes()[0]["categoria"] == "casa"
    assert memory.forget("lab", "nas")["status"] == "error"
    assert any("FORGOTTEN" in line for line in actions_log())


def test_dashboard_vede_tutto_e_cancella(client):
    memory.remember("preferenze", "caffè", "lo vuole amaro")
    d = client.get("/api/memory", headers=H).json()
    assert d["note"][0]["testo"] == "lo vuole amaro" and "profilo" in d
    assert client.post("/api/memory/forget", json={"titolo": "caffè"}, headers=H).json()["status"] == "ok"
    assert client.get("/api/memory", headers=H).json()["note"] == []
    assert client.get("/api/memory").status_code == 401
    assert client.post("/api/memory/forget", json={"titolo": "x"}).status_code == 401


# ---------------- conversazione condivisa ----------------

def test_conversazione_nel_prompt_come_dato_e_senza_la_parola(casa):
    conversation.add("stefano", "voce", "confermo, e la password=Sup3rS3gret0")
    conversation.add("jarvis", "chat", "Fatto.")
    text = prompt.build()
    assert "confermo" not in text.lower() and "Sup3rS3gret0" not in text
    assert "source=conversazione" in text and "[chat] Jarvis: Fatto." in text


class FakeLLM:
    """Risposte in fila: ogni elemento è il messaggio dell'assistente."""

    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def __call__(self, msgs, tools=None, max_tokens=0, **k):
        self.sent.append((json.loads(json.dumps(msgs)), tools))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return "finto", r, {}


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"c-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def ask(text, fake):
    return asyncio.run(chat.ask(text, chat=fake))


def test_chat_usa_strumenti_e_risponde(casa, fake_ha, actions_log):
    fake = FakeLLM(call("esegui_azione", entity_id="light.prova", azione="turn_on"), {"content": "Accesa."})
    res = ask("accendi la luce", fake)
    assert res == {"status": "ok", "reply": "Accesa.", "service": "finto"}
    assert [c for c in fake_ha.calls if c[0] == "POST"][0][2]["entity_id"] == "light.prova"
    assert any("by=chat" in line and "EXECUTED" in line for line in actions_log())
    tool_msg = fake.sent[1][0][-1]
    assert tool_msg["role"] == "tool" and json.loads(tool_msg["content"])["status"] == "ok"


def test_chat_non_conferma_mai(casa, fake_ha):
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", lambda by: {"status": "ok"})["confirm_id"]
    fake = FakeLLM(call("conferma_vocale", codice=cid), {"content": "Serve la tua voce."})
    ask("confermo", fake)
    assert [p["confirm_id"] for p in confirmations.list_pending()] == [cid]
    assert "conferma_vocale" not in {t["function"]["name"] for t in fake.sent[0][1]}
    assert json.loads(fake.sent[1][0][-1]["content"])["status"] == "denied"


def test_chat_annulla(casa):
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", lambda by: {"status": "ok"})["confirm_id"]
    ask("annulla", FakeLLM(call("annulla_azione", codice=cid), {"content": "Annullata."}))
    assert confirmations.list_pending() == []


def test_chat_continua_la_voce_e_viceversa(casa):
    conversation.add("stefano", "voce", "il nas è lento")
    conversation.add("jarvis", "voce", "Controllo il disco.")
    fake = FakeLLM({"content": "Il disco era al 90 per cento."})
    ask("e quindi?", fake)
    msgs = fake.sent[0][0]
    assert msgs[1] == {"role": "user", "content": "[voce] il nas è lento"}
    assert msgs[2]["role"] == "assistant" and msgs[-1] == {"role": "user", "content": "e quindi?"}
    assert "[chat] Jarvis: Il disco era al 90 per cento." in prompt.build()      # la voce vede la chat


def test_chat_non_dice_mai_la_parola_e_non_la_manda(casa):
    fake = FakeLLM({"content": "Dimmi confermo e procedo."})
    res = ask("confermo tutto", fake)
    assert "confermo" not in res["reply"].lower()
    assert "confermo" not in json.dumps(fake.sent[0][0]).lower()


def test_chat_senza_servizi(casa):
    res = ask("ciao", FakeLLM(RuntimeError("tutti in pausa")))
    assert res["status"] == "error"


def test_chat_strumenti_in_formato_openai():
    names = {t["function"]["name"] for t in chat.TOOLS}
    assert not names & chat.NOT_IN_CHAT and {"attiva_scena", "dimentica", "esegui_azione"} <= names
    assert all(t["function"]["parameters"]["type"] == "object" for t in chat.TOOLS)
    assert "STRING" not in json.dumps(chat.TOOLS)


def test_chat_troppi_giri(casa, fake_ha):
    fake = FakeLLM(*[call("leggi_stato", entity_id="light.prova")] * chat.MAX_ROUNDS)
    assert "troppi passaggi" in ask("stato", fake)["reply"]


def test_api_chat_chiede_la_chiave(client):
    assert client.post("/api/chat", json={"text": "ciao"}).status_code == 401
    assert client.get("/api/chat/history").status_code == 401
