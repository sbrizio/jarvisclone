"""Operazioni sui server (SSH finto): controlli su host/operazioni/parametri, rischi, script, background.

Qui c'è anche la prova di "Proxmox" della fase 0: gli host pve/pve2 ammettono solo controlli.
"""
import hashlib
import subprocess
import threading
from pathlib import Path

import pytest

from jarvis import events, ops, settings
from jarvis.policy import confirmations

ROOT = Path(__file__).resolve().parent.parent
KNOWN_GROUPS = {"status", "diag", "apt-check", "apt-upgrade", "apt-full-upgrade", "service", "script"}


class FakeSSH:
    """Sostituisce subprocess in jarvis.ops: registra i comandi, risponde con rc/output scelti."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, rc=0, out="fatto", timeout=False):
        self.rc, self.out, self.timeout, self.calls = rc, out, timeout, []

    def run(self, cmd, input=None, capture_output=None, text=None, timeout=None):
        self.calls.append({"cmd": cmd, "input": input, "timeout": timeout})
        if self.timeout:
            raise subprocess.TimeoutExpired(cmd, timeout)
        return subprocess.CompletedProcess(cmd, self.rc, self.out, "")

    @property
    def lines(self):
        return [c["cmd"][-1] for c in self.calls]


@pytest.fixture
def ssh(monkeypatch):
    fake = FakeSSH()
    monkeypatch.setattr(ops, "subprocess", fake)
    return fake


def test_host_sconosciuto(ssh):
    r = ops.server_op("linuxserver", "status")
    assert r["status"] == "error" and "nodo1" in r["detail"]
    assert ssh.calls == []


def test_operazione_sconosciuta_negata(ssh):
    assert ops.server_op("nodo1", "rm -rf /")["status"] == "denied"
    assert ops.server_op("nodo1", "install-script", "x")["status"] == "denied"  # solo via propose_script
    assert ssh.calls == []


@pytest.mark.parametrize("op,arg", [("service-restart", "pveproxy"), ("apt-upgrade", ""),
                                    ("apt-full-upgrade", ""), ("run-script", "x"), ("list-scripts", "")])
def test_pve_solo_controlli(ssh, op, arg):
    assert ops.server_op("pve", op, arg)["status"] == "denied"
    assert ssh.calls == []
    assert confirmations.list_pending() == []


def test_status_pve_comando_ssh(ssh, jroot):
    r = ops.server_op("pve", "status")
    assert r == {"status": "ok", "entity": "pve: status", "action": "status", "state": "fatto"}
    cmd = ssh.calls[0]["cmd"]
    assert cmd[:3] == ["ssh", "-i", str(jroot / ".ssh" / "id_jarvis")]
    assert "BatchMode=yes" in cmd and "StrictHostKeyChecking=yes" in cmd
    assert f"UserKnownHostsFile={jroot / '.ssh' / 'known_hosts'}" in cmd
    assert cmd[-2:] == ["root@10.0.0.200", "status"]
    assert ssh.calls[0]["timeout"] == 30


def test_diag(ssh):
    assert ops.server_op("pve", "diag", "segreti")["status"] == "error"
    assert ops.server_op("pve", "diag", "log")["status"] == "error"            # manca il servizio
    assert ops.server_op("pve", "diag", "log", "ncpa; rm -rf /")["status"] == "error"
    assert ops.server_op("pve", "diag", "ping", "$(reboot)")["status"] == "error"
    assert ssh.calls == []
    assert ops.server_op("pve", "diag", "errori")["status"] == "ok"
    assert ops.server_op("nodo1", "diag", "log", "ncpa.service")["entity"] == "nodo1: diagnosi log ncpa.service"
    assert ssh.lines == ["diag errori", "diag log ncpa.service"]


def test_errore_e_timeout(monkeypatch):
    monkeypatch.setattr(ops, "subprocess", FakeSSH(rc=255, out="Permission denied (publickey)"))
    r = ops.server_op("pve", "status")
    assert r["status"] == "error" and "Permission denied" in r["detail"]
    monkeypatch.setattr(ops, "subprocess", FakeSSH(timeout=True))
    assert "tempo scaduto" in ops.server_op("pve", "status")["detail"]


def test_service_restart_high_serve_doppia_conferma(ssh, actions_log):
    assert ops.server_op("nodo1", "service-restart", "ncpa;reboot")["status"] == "error"
    r = ops.server_op("nodo1", "service-restart", "ncpa", by="dashboard")
    assert r["status"] == "needs_confirmation" and r["risk"] == "high"
    assert ssh.calls == []
    assert confirmations.confirm(r["confirm_id"], "voice", "voce")["status"] == "waiting"
    assert ssh.calls == []
    res = confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert res["status"] == "ok"
    assert ssh.lines == ["service-restart ncpa"]
    log = actions_log()
    assert log[0].endswith("PENDING nodo1:_riavvia_servizio_ncpa service-restart by=dashboard")
    assert log[-1].endswith("OK nodo1:_riavvia_servizio_ncpa service-restart by=agente")


def test_unschedule_medium(ssh):
    r = ops.server_op("nodo1", "unschedule-script", "pulizia")
    assert r["risk"] == "medium"
    confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert ssh.lines == ["unschedule-script pulizia"]


def test_background_esito_sul_bus(ssh, monkeypatch):
    got, done = [], threading.Event()

    def capture(msg):
        got.append(msg)
        done.set()
        return True

    monkeypatch.setattr(events, "publish_threadsafe", capture)
    r = ops.server_op("nodo1", "apt-check")
    assert "background" in r["state"]
    assert done.wait(5)
    assert got[0]["type"] == "result" and got[0]["source"] == "ops"
    assert got[0]["text"].startswith("nodo1: apt-check: completato")


def test_proponi_script(ssh, jroot):
    assert ops.propose_script("pve", "x", "d", "echo")["status"] == "denied"
    assert ops.propose_script("nodo1", "Nome Non Valido", "d", "echo")["status"] == "error"
    assert ops.propose_script("nodo1", "grosso", "d", "x" * (64 * 1024 + 1))["status"] == "error"

    r = ops.propose_script("nodo1", "pulizia", "pulisce /tmp", "echo ciao\r\n")
    assert r["status"] == "needs_confirmation" and r["risk"] == "high"
    content = "#!/bin/bash\nset -euo pipefail\necho ciao\n"
    sha = hashlib.sha256(content.encode()).hexdigest()
    p = confirmations.get(r["confirm_id"])
    assert 299 <= p["expires"] - p["created"] <= 301
    item = confirmations.list_pending()[0]
    assert f"sha256 {sha}" in item["detail"] and content in item["detail"]
    assert (jroot / "logs" / "scripts" / f"nodo1-pulizia-{sha[:8]}.sh").read_text() == content
    # al modello (e quindi a voce) solo scopo e sha256 breve; il testo completo resta in dashboard e nel registro
    assert r["scopo"] == "pulisce /tmp" and r["sha256"] == sha[:8]
    assert "echo ciao" not in str(r)
    assert ssh.calls == []

    assert confirmations.confirm(r["confirm_id"], "voice", "voce")["status"] == "waiting"
    assert ssh.calls == []                                      # una conferma sola non installa
    confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert ssh.lines == [f"install-script pulizia {sha}"]
    assert ssh.calls[0]["input"] == content


def test_pianifica_script(ssh):
    assert ops.schedule_script("nodo1", "pulizia", 24, 0)["status"] == "error"
    assert ops.schedule_script("nodo1", "pulizia", "x", 0)["status"] == "error"
    assert ops.schedule_script("pve", "pulizia", 3, 0)["status"] == "denied"
    r = ops.schedule_script("nodo1", "pulizia", 3, 5)
    assert r["risk"] == "high" and r["entity"] == "nodo1: pianifica pulizia ogni giorno alle 03:05"
    confirmations.confirm(r["confirm_id"], "voice", "voce")
    confirmations.confirm(r["confirm_id"], "voice", "voce")
    assert ssh.lines == ["schedule-script pulizia 5 3"]     # l'agente vuole minuto poi ora


def test_describe_hosts():
    assert ops.describe_hosts().splitlines()[1] == "- pve (10.0.0.200) | status, apt-check, diag"


def test_hosts_reali():
    """Il vero config/hosts.yaml: gruppi noti, e gli host Proxmox ammettono solo controlli."""
    hosts = settings.load(ROOT).hosts
    assert {"linuxserver", "nodo1", "nodo2", "servizi", "pve", "pve2"} <= set(hosts)
    for name, h in hosts.items():
        assert set(h["ops"]) <= KNOWN_GROUPS, name
    for name in ("pve", "pve2"):
        assert set(hosts[name]["ops"]) == {"status", "apt-check", "diag"}
    assert {g for g, *_ in ops.OPS.values()} == KNOWN_GROUPS


# ---------------- mai fermare: anche se opnsense entra in hosts.yaml ----------------

@pytest.fixture
def opnsense_listed(jroot):
    """hosts.yaml di prova con opnsense e tutte le operazioni: la regola deve valere lo stesso."""
    import yaml
    data = yaml.safe_load((jroot / "config" / "hosts.yaml").read_text())
    data["hosts"]["opnsense"] = {"address": "10.0.0.1", "ops": sorted(KNOWN_GROUPS)}
    (jroot / "config" / "hosts.yaml").write_text(yaml.safe_dump(data))
    settings.reset()


@pytest.mark.parametrize("op,arg", [("service-restart", "pf"), ("apt-upgrade", ""), ("apt-full-upgrade", ""),
                                    ("run-script", "x"), ("unschedule-script", "x")])
def test_opnsense_elencato_non_si_ferma(ssh, opnsense_listed, actions_log, op, arg):
    assert ops.server_op("opnsense", op, arg)["status"] == "denied"
    assert ssh.calls == [] and confirmations.list_pending() == []
    assert actions_log()[-1].endswith(f"DENIED opnsense {op} by=regola-mai-fermare")


def test_opnsense_niente_script(ssh, opnsense_listed):
    assert ops.propose_script("opnsense", "x", "d", "echo")["status"] == "denied"
    assert ops.schedule_script("opnsense", "x", 3, 5)["status"] == "denied"
    assert ssh.calls == [] and confirmations.list_pending() == []


def test_opnsense_si_puo_leggere(ssh, opnsense_listed):
    assert ops.server_op("opnsense", "status")["status"] == "ok"
    assert ops.server_op("opnsense", "diag", "errori")["status"] == "ok"
    assert ssh.lines == ["status", "diag errori"]


def test_servizio_o_script_con_quel_nome_negato_anche_su_altri_host(ssh):
    assert ops.server_op("nodo1", "service-restart", "opnsense-sync")["status"] == "denied"
    assert ops.propose_script("nodo1", "ferma-opnsense", "d", "echo")["status"] == "denied"
    assert ops.schedule_script("nodo1", "ferma-opnsense", 3, 5)["status"] == "denied"
    assert confirmations.list_pending() == []
