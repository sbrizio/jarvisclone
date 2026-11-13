"""Accensione del PC: entità virtuale wol.* elencata in entities.yaml, MAC in config.yaml, pacchetto mandato da HA."""
from pathlib import Path

import pytest
import yaml

from jarvis import actions, house, settings
from jarvis.policy import rules

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def wol(jroot):
    ent = yaml.safe_load((jroot / "config" / "entities.yaml").read_text())
    ent["wol"] = [{"id": "wol.pc", "risk": "low"}, {"id": "wol.senza_mac", "risk": "low"}]
    (jroot / "config" / "entities.yaml").write_text(yaml.safe_dump(ent))
    cfg = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    cfg["wake_on_lan"] = {"wol.pc": "10:7C:61:74:28:07", "wol.senza_mac": "non-un-mac"}
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(cfg))
    settings.reset()


def posts(fake):
    return [c for c in fake.calls if c[0] == "POST"]


def test_accende_il_pc_via_ha(wol, fake_ha, actions_log):
    res = actions.request_action("wol.pc", "press")
    assert res["status"] == "ok"
    (_, url, body, _), = posts(fake_ha)
    assert url.endswith("/api/services/wake_on_lan/send_magic_packet") and body == {"mac": "10:7C:61:74:28:07"}
    assert any("wol.pc press" in line and "EXECUTED" in line for line in actions_log())


def test_mac_non_valido_non_manda_niente(wol, fake_ha):
    assert actions.request_action("wol.senza_mac", "press")["status"] == "error" and not posts(fake_ha)


@pytest.mark.parametrize("entity,action", [("wol.pc", "turn_off"), ("wol.pc", "read"), ("wol.altro", "press")])
def test_solo_press_e_solo_elencati(wol, fake_ha, entity, action):
    assert actions.request_action(entity, action)["status"] == "denied"
    assert not posts(fake_ha)


def test_configurazione_vera():
    s = settings.load(ROOT)
    table = rules.load_risk_table(s.entities)
    assert table["wol.pc_windows"] == "low"
    assert s.config["wake_on_lan"]["wol.pc_windows"] == "10:7C:61:74:28:07"


def test_postazione_vera_accende_il_pc_e_non_il_nas(monkeypatch):
    monkeypatch.setenv("JARVIS_ROOT", str(ROOT))
    settings.reset()
    steps = [s["entity"] for s in house.steps_of("scrivania")]
    assert "wol.pc_windows" in steps and "button.wake_on_lan_2c_56_dc_4b_1b_2f" not in steps
