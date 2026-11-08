"""Conferme: solo a voce. medium = una conferma, high = due conferme separate, scadenza, rifiuto, registro."""
import time

import pytest

from jarvis.policy import confirmations


class Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, by):
        self.calls.append(by)
        return {"status": "ok", "by": by}


def test_la_dashboard_non_e_un_canale_di_conferma():
    run = Runner()
    r = confirmations.add("switch.media", "turn_on", "medium", "voce", run)
    assert r["status"] == "needs_confirmation" and r["risk"] == "medium"
    assert confirmations.confirm(r["confirm_id"], "visual", "dashboard")["status"] == "error"
    assert run.calls == []


def test_medium_basta_la_voce():
    run = Runner()
    r = confirmations.add("switch.media", "turn_on", "medium", "voce", run)
    confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert run.calls == ["voce"]


def test_high_servono_due_conferme_a_voce():
    run = Runner()
    cid = confirmations.add("button.riavvia", "press", "high", "voce", run)["confirm_id"]
    w = confirmations.confirm(cid, "voice", "voce")
    assert w["status"] == "waiting" and w["missing"] == ["voice"] and w["got"] == ["voice"] and w["needs"] == 2
    assert run.calls == []
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "ok"
    assert run.calls == ["voce"]
    assert confirmations.list_pending() == []


def test_high_la_prima_conferma_sposta_last_change(monkeypatch):
    """Così la seconda conferma vale solo per una frase iniziata dopo la prima."""
    now = [1000.0]
    monkeypatch.setattr(confirmations.time, "time", lambda: now[0])
    cid = confirmations.add("button.riavvia", "press", "high", "voce", Runner())["confirm_id"]
    assert confirmations.last_change() == 1000.0
    now[0] = 1005.0
    confirmations.confirm(cid, "voice", "voce")
    assert confirmations.last_change() == 1005.0


@pytest.mark.parametrize("risk", ["low", "", None, "boh"])
def test_rischio_non_medium_diventa_high(risk):
    r = confirmations.add("x", "y", risk, "voce", Runner())
    assert r["risk"] == "high"


def test_canale_non_valido():
    run = Runner()
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", run)["confirm_id"]
    for ch in ("telegram", "gesto", "", "VOICE"):
        assert confirmations.confirm(cid, ch, "x")["status"] == "error"
    assert run.calls == []
    assert len(confirmations.list_pending()) == 1


def test_codice_inesistente():
    assert confirmations.confirm("abcdef", "voice", "voce")["status"] == "expired"
    assert confirmations.reject("abcdef", "dashboard")["status"] == "expired"


def test_scadenza(monkeypatch, actions_log):
    run = Runner()
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", run)["confirm_id"]
    later = time.time() + 61
    monkeypatch.setattr(confirmations.time, "time", lambda: later)
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "expired"
    assert run.calls == []
    assert any(" EXPIRED switch.media turn_on by=system" in line for line in actions_log())


def test_ttl_personalizzato():
    cid = confirmations.add("x", "y", "high", "voce", Runner(), ttl=300)["confirm_id"]
    p = confirmations.get(cid)
    assert 299 <= p["expires"] - p["created"] <= 301


def test_rifiuto():
    run = Runner()
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", run)["confirm_id"]
    assert confirmations.reject(cid, "dashboard")["status"] == "rejected"
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "expired"
    assert run.calls == []


def test_elenco_e_get():
    cid = confirmations.add("button.riavvia", "press", "high", "voce", Runner(), detail="dettaglio")["confirm_id"]
    confirmations.add("switch.media", "turn_on", "medium", "voce", Runner())
    items = {i["confirm_id"]: i for i in confirmations.list_pending()}
    assert items[cid]["needs"] == 2 and items[cid]["detail"] == "dettaglio"
    assert sorted(i["needs"] for i in items.values()) == [1, 2]
    confirmations.confirm(cid, "voice", "voce")
    assert confirmations.get(cid)["got"] == ["voice"]
    assert "run" not in confirmations.get(cid)


def test_registro_con_chi_ha_chiesto_e_chi_ha_confermato(actions_log):
    """Correzione del v1: PENDING riporta chi ha chiesto (prima era sempre 'voce')."""
    cid = confirmations.add("nodo1: riavvia servizio ncpa", "service-restart", "high", "dashboard",
                            Runner())["confirm_id"]
    confirmations.confirm(cid, "voice", "voce")
    confirmations.confirm(cid, "voice", "voce")
    lines = actions_log()
    assert lines[0].endswith("PENDING nodo1:_riavvia_servizio_ncpa service-restart by=dashboard")
    assert lines[1].endswith("CONFIRM_VOICE_1 nodo1:_riavvia_servizio_ncpa service-restart by=voce")
    assert lines[2].endswith("CONFIRMED nodo1:_riavvia_servizio_ncpa service-restart by=voce")


def test_registro_non_si_lascia_spezzare(actions_log):
    confirmations.add("finta\n2026-01-01 00:00:00 CONFIRMED x", "y", "high", "voce\nby=altro", Runner())
    assert len(actions_log()) == 1


def test_rifiuto_cambia_l_elenco(monkeypatch):
    """La conferma a voce vale solo per frasi successive: un annullamento deve spostare questo istante."""
    cid = confirmations.add("switch.media", "turn_on", "medium", "voce", lambda by: {})["confirm_id"]
    before = confirmations.last_change()
    monkeypatch.setattr(confirmations.time, "time", lambda: before + 5)
    confirmations.reject(cid, "voce")
    assert confirmations.last_change() == before + 5
