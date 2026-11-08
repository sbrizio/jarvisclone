"""Home Assistant (finto): letture, esecuzioni, conferme, errori, meteo, catalogo."""
from datetime import date

from jarvis import actions, ha
from jarvis.policy import confirmations, rules


def _posts(fake):
    return [c for c in fake.calls if c[0] == "POST"]


def test_lettura(fake_ha):
    r = actions.request_action("light.prova", "read", "voce")
    assert r == {"entity": "light.prova", "action": "read", "status": "ok", "state": "off"}
    method, url, _, headers = fake_ha.calls[0]
    assert (method, url) == ("GET", "http://ha.test:8123/api/states/light.prova")
    assert headers == {"Authorization": "Bearer token-ha-di-prova"}
    assert _posts(fake_ha) == []


def test_low_eseguita_subito(fake_ha, actions_log):
    r = actions.request_action("light.prova", "turn_on", "voce")
    assert r["status"] == "ok"
    assert _posts(fake_ha) == [("POST", "http://ha.test:8123/api/services/light/turn_on",
                                {"entity_id": "light.prova"}, {"Authorization": "Bearer token-ha-di-prova"})]
    assert actions_log()[-1].endswith("EXECUTED light.prova turn_on by=voce")


def test_luminosita(fake_ha):
    assert actions.request_action("light.prova", "turn_on", "voce", 40)["status"] == "ok"
    assert _posts(fake_ha)[0][2] == {"entity_id": "light.prova", "brightness_pct": 40}


def test_luminosita_non_valida_negata(fake_ha):
    for entity, action, value in [("light.prova", "turn_on", 0), ("light.prova", "turn_on", 101),
                                  ("light.prova", "turn_off", 50), ("light.prova", "turn_on", "tanta"),
                                  ("switch.media", "turn_on", 50)]:
        assert actions.request_action(entity, action, "voce", value)["status"] == "denied"
    assert fake_ha.calls == []


def test_script_turn_on_chiama_il_servizio(fake_ha, monkeypatch):
    monkeypatch.setattr(rules, "risk_table", lambda: {"script.cast": "low"})
    assert actions.request_action("script.cast", "turn_on", "voce")["status"] == "ok"
    assert _posts(fake_ha)[0][1:3] == ("http://ha.test:8123/api/services/script/turn_on", {"entity_id": "script.cast"})
    assert actions.request_action("script.cast", "turn_off", "voce")["status"] == "denied"


def test_negata_nessuna_chiamata(fake_ha, actions_log):
    assert actions.request_action("switch.non_esiste", "turn_on", "api")["status"] == "denied"
    assert actions.request_action("sensor.cpu", "turn_on", "api")["status"] == "denied"
    assert fake_ha.calls == []
    assert actions_log()[-1].endswith("DENIED sensor.cpu turn_on by=api")


def test_medium_aspetta_poi_esegue(fake_ha, actions_log):
    r = actions.request_action("switch.media", "turn_on", "mark-lv")
    assert r["status"] == "needs_confirmation" and r["risk"] == "medium"
    assert fake_ha.calls == []
    res = confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert res["status"] == "ok"
    assert _posts(fake_ha)[0][1].endswith("/api/services/switch/turn_on")
    log = actions_log()
    assert log[0].endswith("PENDING switch.media turn_on by=mark-lv")
    assert log[-1].endswith("EXECUTED switch.media turn_on by=voce")


def test_high_non_esegue_con_una_sola_conferma(fake_ha):
    cid = actions.request_action("button.riavvia", "press", "voce")["confirm_id"]
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "waiting"
    assert fake_ha.calls == []
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "ok"
    assert _posts(fake_ha)[0][1].endswith("/api/services/button/press")


def test_errore_ha(fake_ha, actions_log):
    fake_ha.fail = 500
    r = actions.request_action("light.prova", "turn_off", "voce")
    assert r["status"] == "error" and "500" in r["detail"]
    assert actions_log()[-1].endswith("ERROR light.prova turn_off by=voce")


def test_meteo_con_previsioni(fake_ha):
    fake_ha.states["weather.casa"] = {"entity_id": "weather.casa", "state": "rainy",
                                      "attributes": {"temperature": 14, "humidity": 80, "wind_speed": 9}}
    fc = [{"datetime": f"2026-11-{d:02d}T12:00:00+00:00", "condition": c, "temperature": 15, "templow": 8,
           "precipitation": 1.2, "precipitation_probability": p}
          for d, c, p in [(2, "sunny", 0), (3, "rainy", 70), (4, "cloudy", None), (5, "sunny", 10),
                          (6, "fog", 0), (7, "snowy", 5)]]
    fake_ha.forecast = {"service_response": {"weather.casa": {"forecast": fc}}}
    out = ha.weather("weather.casa", today=date(2026, 11, 3))
    assert out["state"] == "pioggia"
    assert out["adesso"] == "pioggia, 14°, umidità 80%, vento 9 km/h"
    assert len(out["previsioni"]) == 4                         # massimo 4, il 2/11 (passato) è saltato
    assert out["previsioni"][0].startswith("oggi 3/11: pioggia, max 15°, min 8°, pioggia 1.2 mm (70%)")
    assert out["previsioni"][1].startswith("domani 4/11: nuvoloso")
    assert "(" not in out["previsioni"][1]                     # probabilità assente: niente percentuale
    assert out["previsioni"][2].startswith("giovedì 5/11")


def test_meteo_previsioni_non_disponibili(fake_ha):
    fake_ha.states["weather.casa"] = {"entity_id": "weather.casa", "state": "sunny", "attributes": {}}
    fake_ha.forecast = 500
    out = ha.weather("weather.casa")
    assert out["state"] == "sereno"
    assert out["previsioni"].startswith("non disponibili")


def test_meteo_passa_da_request_action(fake_ha):
    fake_ha.states["weather.casa"] = {"entity_id": "weather.casa", "state": "fog", "attributes": {}}
    r = actions.request_action("weather.casa", "read", "voce")
    assert r["status"] == "ok" and r["state"] == "nebbia" and "previsioni" in r


def test_catalogo(fake_ha):
    cat = {c["id"]: c for c in ha.catalog(rules.risk_table(), rules.ALLOWED_ACTIONS)}
    assert set(cat) == set(rules.risk_table())
    assert cat["light.prova"] == {"id": "light.prova", "name": "Luce di prova", "state": "off", "risk": "low",
                                  "actions": ["read", "turn_off", "turn_on"]}
    assert cat["switch.alta"]["state"] == "sconosciuto" and cat["switch.alta"]["name"] == "switch.alta"
    assert cat["lock.porta"]["actions"] == []


def test_rete_reale_bloccata():
    """Garanzia del conftest: senza finto, una chiamata a HA non esce dalla VM."""
    import pytest
    with pytest.raises(Exception, match="rete reale vietata"):
        actions.request_action("light.prova", "read", "voce")
