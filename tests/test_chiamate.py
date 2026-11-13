"""Blocco 6 del v3: chiamate, messaggi e timer con i Comandi rapidi, via notifica dell'app Home Assistant."""
import pytest
import yaml

from jarvis import calls, settings
from jarvis.voice import prompt
from tests.conftest import DASHBOARD_KEY


@pytest.fixture
def phone(jroot, fake_ha):
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    data["chiamate"] = {"notify": "mobile_app_iphone_di_stefano", "comandi": {"chiama": "Chiama"}}
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    (jroot / "config" / "rubrica.yaml").write_text(yaml.safe_dump({"contatti": {"Mamma": "Mamma Rossi"}}))
    settings.reset()
    return fake_ha


def sent(fake):
    return [c for c in fake.calls if c[0] == "POST"]


def test_chiama_manda_la_notifica_con_il_comando_rapido(phone, actions_log):
    res = calls.request("chiama", "mamma")
    assert res["status"] == "ok" and "tocca" in res["state"]
    (_, url, body, _), = sent(phone)
    assert url.endswith("/api/services/notify/mobile_app_iphone_di_stefano")
    assert body["data"]["shortcut"] == {"name": "Chiama", "contatto": "Mamma Rossi"}
    assert any("NOTIFIED" in line for line in actions_log())


def test_solo_contatti_della_rubrica(phone, actions_log):
    assert calls.request("chiama", "sconosciuto")["status"] == "denied"
    assert calls.request("messaggio", "", "ciao")["status"] == "denied"
    assert not sent(phone)


def test_messaggio_filtrato_e_limitato(phone):
    calls.request("messaggio", "mamma", f"la chiave è {DASHBOARD_KEY}")
    assert DASHBOARD_KEY not in str(sent(phone))
    assert calls.request("messaggio", "mamma", "x" * 301)["status"] == "error"
    assert calls.request("messaggio", "mamma", "")["status"] == "error"


@pytest.mark.parametrize("minuti,ok", [(10, True), ("5", True), (0, False), (601, False), ("tanti", False)])
def test_timer(phone, minuti, ok):
    res = calls.request("timer", minuti=minuti)
    assert (res["status"] == "ok") is ok
    if ok:
        assert sent(phone)[0][2]["data"]["shortcut"] == {"name": "Timer", "minuti": str(int(minuti))}


def test_senza_servizio_configurato(jroot, fake_ha):
    assert "chiamate.notify" in calls.request("timer", minuti=5)["detail"]
    assert not sent(fake_ha)


def test_servizio_strano_rifiutato(phone, jroot):
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    data["chiamate"]["notify"] = "../services/light/turn_on"
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()
    assert calls.request("timer", minuti=5)["status"] == "error" and not sent(phone)


def test_ha_giu(phone):
    phone.fail = 500
    assert calls.request("chiama", "mamma")["status"] == "error"


def test_azione_sconosciuta(phone):
    assert calls.request("videochiamata", "mamma")["status"] == "error"


def test_rubrica_nel_prompt(phone):
    assert "Solo i contatti della rubrica: mamma" in " ".join(prompt.build().split())


def test_rubrica_vera_parte_vuota():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert yaml.safe_load((root / "config/rubrica.yaml").read_text())["contatti"] == {}


def test_nomi_dei_comandi_da_config(phone):
    calls.request("chiama", "mamma")
    calls.request("messaggio", "mamma", "ciao")
    names = [c[2]["data"]["shortcut"]["name"] for c in sent(phone)]
    assert names == ["Chiama", "Manda messaggio"]
    assert "Messaggio a Mamma Rossi" in sent(phone)[1][2]["message"]
