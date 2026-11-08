"""Regole di rischio: ciò che non è elencato è negato; decide il codice."""
from pathlib import Path

import pytest

from jarvis import settings
from jarvis.policy import rules

ROOT = Path(__file__).resolve().parent.parent


def test_entita_non_elencata_negata():
    assert rules.decide("light.non_esiste", "turn_on") == "deny"
    assert rules.decide("light.non_esiste", "read") == "deny"


def test_defaults_ignorato():
    # nel file di prova defaults dice "low": non deve aprire niente
    assert rules.decide("switch.qualunque", "turn_on") == "deny"


def test_azione_non_prevista_per_il_tipo_negata():
    assert rules.decide("light.prova", "press") == "deny"
    assert rules.decide("sensor.cpu", "turn_on") == "deny"
    assert rules.decide("button.riavvia", "read") == "deny"  # i pulsanti non hanno read


def test_tipo_senza_azioni_consentite_sempre_negato():
    assert rules.decide("lock.porta", "read") == "deny"
    assert rules.decide("lock.porta", "unlock") == "deny"


def test_lettura_consentita_anche_su_entita_high():
    assert rules.decide("switch.alta", "read") == "allow"
    assert rules.decide("sensor.cpu", "read") == "allow"


@pytest.mark.parametrize("entity,action,expected", [
    ("light.prova", "turn_on", "allow"),
    ("switch.media", "turn_on", "confirm"),
    ("switch.alta", "turn_off", "confirm"),
    ("button.riavvia", "press", "confirm"),
])
def test_livelli(entity, action, expected):
    assert rules.decide(entity, action) == expected


def test_tabella_passata_esplicitamente():
    assert rules.decide("light.x", "turn_on", {"light.x": "low"}) == "allow"
    assert rules.decide("light.prova", "turn_on", {}) == "deny"


def test_rischio_non_valido_blocca():
    with pytest.raises(ValueError):
        rules.load_risk_table({"luci": [{"id": "light.a", "risk": "bassissimo"}]})
    with pytest.raises(ValueError):
        rules.load_risk_table({"luci": [{"id": "light.a"}]})


def test_config_reale_valida():
    """Il vero config/entities.yaml del v2 si carica e non contiene una sezione defaults."""
    real = settings.load(ROOT)
    table = rules.load_risk_table(real.entities)
    assert "defaults" not in real.entities
    assert len(table) > 0
    assert table["switch.pc_socket_1"] == "high"
    assert table["button.pve_riavvia"] == "high"
    for eid in table:
        assert eid.split(".")[0] in rules.ALLOWED_ACTIONS, f"{eid}: tipo senza azioni consentite"


# ---------------- mai fermare ----------------

@pytest.mark.parametrize("name", ["opnsense", "OPNsense", "opn-sense", "button.opnsense_reboot", "switch.OPN_sense"])
def test_elenco_mai_fermare(name):
    assert rules.never_stop(name)


def test_altri_nomi_non_toccati():
    assert not rules.never_stop("nodo1", "ncpa", "button.pve_riavvia")


@pytest.mark.parametrize("entity,action", [("button.opnsense_reboot", "press"), ("switch.opnsense_power", "turn_off"),
                                           ("switch.opnsense_power", "turn_on")])
def test_entita_mai_fermare_negata_anche_se_elencata_low(entity, action):
    assert rules.decide(entity, action, {entity: "low"}) == "deny"


def test_entita_mai_fermare_si_puo_leggere():
    assert rules.decide("switch.opnsense_power", "read", {"switch.opnsense_power": "high"}) == "allow"


def test_sezioni_che_non_sono_elenchi_si_ignorano():
    table = rules.load_risk_table({"defaults": [{"id": "light.x", "risk": "low"}], "nota": "testo",
                                   "luci": [{"id": "light.y", "risk": "low"}]})
    assert table == {"light.y": "low"}


MEDIA_SCRIPT = {"media_player.tv": "low", "script.cast": "low"}


@pytest.mark.parametrize("action", ["turn_on", "turn_off", "media_play", "media_pause", "volume_up", "volume_down",
                                    "read"])
def test_media_player_azioni_consentite(action):
    assert rules.decide("media_player.tv", action, MEDIA_SCRIPT) == "allow"


@pytest.mark.parametrize("action", ["play_media", "volume_set", "select_source", "press"])
def test_media_player_altre_azioni_negate(action):
    assert rules.decide("media_player.tv", action, MEDIA_SCRIPT) == "deny"


def test_script_solo_turn_on():
    assert rules.decide("script.cast", "turn_on", MEDIA_SCRIPT) == "allow"
    for action in ("turn_off", "toggle", "reload", "read"):
        assert rules.decide("script.cast", action, MEDIA_SCRIPT) == "deny"
    assert rules.decide("script.altro", "turn_on", MEDIA_SCRIPT) == "deny"


def test_entita_vere_nessun_opnsense_e_proxmox_con_i_livelli():
    table = rules.load_risk_table(settings.load(ROOT).entities)
    assert not [e for e in table if "opnsense" in e]
    assert table["button.nodo1_start"] == table["button.nodo1_create_snapshot"] == "medium"
    assert table["button.nodo1_stop"] == table["button.nodo1_riavvia"] == "high"
    assert table["button.pve_shut_down"] == table["button.pve2_riavvia"] == "high"
    assert table["script.cast_dashboard_al_nest"] == "low"
    assert "button.nas_reboot" not in table and "button.stefanoserver_restart" not in table
