"""Ogni test gira su un JARVIS_ROOT temporaneo con YAML di prova.

Garanzie per TUTTI i test (fixture autouse):
  - nessuna connessione di rete reale (socket.connect su IPv4/IPv6 e risoluzione DNS sollevano errore)
  - nessun SSH reale (jarvis.ops non può lanciare processi finché un test non mette un finto)
  - nessun segreto vero: le chiavi sono valori di prova, quelle dei servizi LLM veri vengono tolte
"""
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis import camera, events, house, llm, memory, ops, settings  # noqa: E402
from jarvis.brain import conversation  # noqa: E402
from jarvis.policy import confirmations  # noqa: E402
from jarvis.web import devices, hub  # noqa: E402

DASHBOARD_KEY = "chiave-dashboard-di-prova"
CLIENT_KEY = "chiave-client-di-prova"

TEST_CONFIG = {
    "home_assistant": {"url": "http://ha.test:8123/"},
    "jarvis": {"host": "10.0.0.230", "dashboard_port": 8001, "confirm_timeout_seconds": 60},
    "voice": {"live_models": ["modello-a", "modello-b"], "voce": "Charon", "lingua": "it-IT",
              "vocabolario": ["pve", "pve2", "nodo1", "docker", "confermo"], "barge_in": False},
    "persona": {"nome": "Stefano", "tono": "calmo", "lunghezza": "frasi brevi"},
    "llm": {"max_history": 8, "providers": [
        {"name": "primo", "base_url": "https://primo.test/v1", "key_env": "FAKE_KEY_A", "model": "m-a", "vision": False},
        {"name": "secondo", "base_url": "https://secondo.test/v1/", "key_env": "FAKE_KEY_B", "model": "m-b", "vision": True},
        {"name": "senza-chiave", "base_url": "https://x.test/v1", "key_env": "FAKE_KEY_MISSING", "model": "m-x"},
    ]},
}
TEST_HOSTS = {"hosts": {
    "nodo1": {"address": "10.0.0.12", "ops": ["status", "apt-check", "apt-upgrade", "script", "diag", "service"]},
    "pve": {"address": "10.0.0.200", "ops": ["status", "apt-check", "diag"]},
}}
TEST_ENTITIES = {
    "defaults": {"risk": "low"},  # deve essere ignorato: ciò che non è elencato resta negato
    "luci": [{"id": "light.prova", "risk": "low"}],
    "prese": [{"id": "switch.media", "risk": "medium"}, {"id": "switch.alta", "risk": "high"}],
    "pulsanti": [{"id": "button.riavvia", "risk": "high"}],
    "sola_lettura": [{"id": "sensor.cpu", "risk": "low"}, {"id": "weather.casa", "risk": "low"}],
    "sconosciuti": [{"id": "lock.porta", "risk": "low"}],  # tipo senza azioni consentite
}

REAL_LLM_KEYS = ("GEMINI_API_KEY", "GROQ_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY", "HA_TOKEN",
                 "DASHBOARD_KEY", "CLIENT_KEY", "JARVIS_TEST_MODE")


def _no_network(self, address, *a, **k):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        raise RuntimeError(f"rete reale vietata nei test: {address}")
    return _real_connect(self, address, *a, **k)


_real_connect = socket.socket.connect
_real_getaddrinfo = socket.getaddrinfo


def _no_dns(host, *a, **k):
    if host not in ("localhost", "127.0.0.1", "::1", None):
        raise RuntimeError(f"rete reale vietata nei test (DNS): {host}")
    return _real_getaddrinfo(host, *a, **k)


class NoSubprocess:
    TimeoutExpired = subprocess.TimeoutExpired
    CompletedProcess = subprocess.CompletedProcess

    @staticmethod
    def run(*a, **k):
        raise AssertionError(f"SSH reale vietato nei test: {a[0] if a else k}")


@pytest.fixture(autouse=True)
def jroot(tmp_path, monkeypatch):
    root = tmp_path / "jarvis-root"
    (root / "config").mkdir(parents=True)
    (root / "logs").mkdir()
    (root / "state").mkdir()
    (root / ".ssh").mkdir()
    (root / ".ssh" / "id_jarvis").write_text("chiave finta\n")
    (root / ".ssh" / "id_jarvis.pub").write_text("ssh-ed25519 AAAAfinta jarvis\n")
    (root / ".ssh" / "known_hosts").write_text("")
    for name, data in (("config.yaml", TEST_CONFIG), ("hosts.yaml", TEST_HOSTS), ("entities.yaml", TEST_ENTITIES)):
        (root / "config" / name).write_text(yaml.safe_dump(data))

    for k in REAL_LLM_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    monkeypatch.setenv("HA_TOKEN", "token-ha-di-prova")
    monkeypatch.setenv("DASHBOARD_KEY", DASHBOARD_KEY)
    monkeypatch.setenv("FAKE_KEY_A", "a")
    monkeypatch.setenv("FAKE_KEY_B", "b")
    monkeypatch.delenv("FAKE_KEY_MISSING", raising=False)

    monkeypatch.setattr(socket.socket, "connect", _no_network)
    monkeypatch.setattr(socket, "getaddrinfo", _no_dns)
    monkeypatch.setattr(ops, "subprocess", NoSubprocess)

    settings.reset()
    confirmations.clear()
    devices.clear()
    llm.reset()
    events.clear()
    camera.reset()
    memory.RECENT.clear()
    conversation.clear()
    house.ACTIVE["postazione"] = None
    hub.clients.clear()
    yield root
    settings.reset()
    confirmations.clear()
    events.clear()


@pytest.fixture
def actions_log(jroot):
    """Righe del registro delle azioni del test."""
    def read():
        p = jroot / "logs" / "actions.log"
        return p.read_text().splitlines() if p.exists() else []
    return read


class FakeResponse:
    def __init__(self, status_code=200, data=None, text=""):
        self.status_code, self._data, self.text = status_code, data, text or str(data)

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    def raise_for_status(self):
        import requests
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


@pytest.fixture
def fake_ha(monkeypatch):
    """Home Assistant finto: stati in memoria, ogni chiamata registrata in .calls."""
    import requests
    from jarvis import ha

    class FakeHA:
        RequestException = requests.RequestException
        HTTPError = requests.HTTPError

        def __init__(self):
            self.calls = []
            self.states = {"light.prova": {"entity_id": "light.prova", "state": "off",
                                           "attributes": {"friendly_name": "Luce di prova"}},
                           "sensor.cpu": {"entity_id": "sensor.cpu", "state": "12", "attributes": {}}}
            self.fail = None          # es. 500 per far fallire tutto
            self.forecast = None      # risposta di weather.get_forecasts

        def get(self, url, headers=None, timeout=None):
            self.calls.append(("GET", url, None, headers))
            if self.fail:
                return FakeResponse(self.fail, {})
            if url.endswith("/api/states"):
                return FakeResponse(200, list(self.states.values()))
            eid = url.rsplit("/", 1)[1]
            if eid in self.states:
                return FakeResponse(200, self.states[eid])
            return FakeResponse(404, {})

        def post(self, url, headers=None, json=None, timeout=None):
            self.calls.append(("POST", url, json, headers))
            if self.fail:
                return FakeResponse(self.fail, {})
            if "get_forecasts" in url:
                if isinstance(self.forecast, int):
                    return FakeResponse(self.forecast, {})
                return FakeResponse(200, self.forecast or {})
            return FakeResponse(200, [])

    fake = FakeHA()
    monkeypatch.setattr(ha, "requests", fake)
    return fake
