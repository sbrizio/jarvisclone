"""Blocco 4 del v3: elenco da Proxmox, livelli, vie d'ingresso root (SSH, pct exec, agente QEMU), never_stop in config."""
import json
import subprocess
from pathlib import Path

import pytest
import requests
import yaml
from fastapi.testclient import TestClient

from jarvis import machines, ops, proxmox, settings, shell
from jarvis.policy import confirmations, rules
from jarvis.web import app as webapp
from tests.conftest import DASHBOARD_KEY, FakeResponse

ROOT = Path(__file__).resolve().parent.parent
H = {"X-Jarvis-Key": DASHBOARD_KEY}
GUESTS = [
    {"vmid": 102, "name": "nodo1", "node": "pve", "type": "lxc", "status": "running"},
    {"vmid": 104, "name": "vm-nuova", "node": "pve", "type": "qemu", "status": "stopped"},
    {"vmid": 100, "name": "OPNsense", "node": "pve", "type": "qemu", "status": "stopped"},
    {"vmid": 900, "name": "modello", "node": "pve", "type": "qemu", "status": "stopped", "template": 1},
]


class FakeSSH:
    """Risponde per comando: answer(riga) -> (rc, output)."""
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self, answer=lambda line: (0, "fatto")):
        self.answer, self.calls = answer, []

    def run(self, cmd, input=None, capture_output=None, text=None, timeout=None):
        self.calls.append(cmd)
        rc, out = self.answer(cmd[-1])
        return subprocess.CompletedProcess(cmd, rc, out, "")


@pytest.fixture
def lab(monkeypatch, jroot):
    data = yaml.safe_load((jroot / "config" / "hosts.yaml").read_text())
    data["hosts"]["pve"].update(access="both", node=True)
    data["hosts"]["ct1"] = {"address": "10.0.0.31", "ops": ["status"], "access": "both",
                            "guest": {"node": "pve", "vmid": 102, "type": "ct"}}
    data["hosts"]["vm1"] = {"address": "10.0.0.41", "ops": ["status"], "access": "both",
                            "guest": {"node": "pve", "vmid": 104, "type": "vm"}}
    (jroot / "config" / "hosts.yaml").write_text(yaml.safe_dump(data))
    (jroot / ".ssh" / "id_jarvis_root").write_text("chiave finta\n")
    settings.reset()
    shell._sessions.clear()
    shell._routes.clear()
    proxmox.reset()
    yield jroot
    shell._sessions.clear()
    shell._routes.clear()
    proxmox.reset()


@pytest.fixture
def api(monkeypatch, lab):
    """API di Proxmox finta con token."""
    sent = []

    class R:
        RequestException = requests.RequestException

        @staticmethod
        def get(url, params=None, timeout=None, verify=None, headers=None):
            sent.append((url, params, verify, headers))
            return FakeResponse(200, {"data": GUESTS})

    monkeypatch.setenv("PROXMOX_TOKEN", "jarvis@pve!hud=segreto-finto")
    data = yaml.safe_load((lab / "config" / "config.yaml").read_text())
    data["proxmox"] = {"api_host": "10.0.0.200", "port": 8006, "verify_tls": False}
    (lab / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()
    monkeypatch.setattr(proxmox, "requests", R)
    return sent


def open_root(host):
    res = shell.connect(host, "root")
    assert res["status"] == "needs_confirmation", res
    confirmations.confirm(res["confirm_id"], "voice", "voce")
    assert confirmations.confirm(res["confirm_id"], "voice", "voce")["status"] == "ok"


# ---------------- la configurazione vera ----------------

def test_hosts_veri_both_e_guest_coerenti():
    hosts = settings.load(ROOT).hosts
    assert all(h["access"] == "both" for h in hosts.values())
    nodes = {n for n, h in hosts.items() if h.get("node")}
    for name, h in hosts.items():
        if "guest" in h:
            assert h["guest"]["node"] in nodes and h["guest"]["type"] in ("ct", "vm"), name
    assert not any(rules.never_stop(n) for n in hosts)


def test_never_stop_vero_in_config():
    assert settings.load(ROOT).config["jarvis"]["never_stop"] == ["opnsense"]


# ---------------- Proxmox ----------------

def test_senza_token_solo_hosts_yaml(lab):
    assert proxmox.guests() is None
    names = [m["name"] for m in machines.inventory()]
    assert "ct1" in names and "vm-nuova" not in names


def test_elenco_da_proxmox(api):
    rows = {m["name"]: m for m in machines.inventory()}
    assert rows["ct1"]["status"] == "running" and rows["ct1"]["origin"] == "hosts.yaml"      # stesso vmid
    assert rows["vm1"]["status"] == "stopped"                                                # 104 è vm1
    assert rows["OPNsense"]["never_stop"] and rows["OPNsense"]["access"] == "limited" and rows["OPNsense"]["new"]
    assert "modello" not in rows                                                             # i template no
    url, params, verify, headers = api[0]
    assert url == "https://10.0.0.200:8006/api2/json/cluster/resources" and params == {"type": "vm"}
    assert headers["Authorization"] == "PVEAPIToken=jarvis@pve!hud=segreto-finto" and verify is False


def test_una_richiesta_ogni_minuto(api):
    proxmox.guests()
    proxmox.guests()
    assert len(api) == 1


def test_api_giu_niente_elenco(monkeypatch, api):
    class Down:
        RequestException = requests.RequestException

        @staticmethod
        def get(*a, **k):
            raise requests.ConnectionError("giù")
    monkeypatch.setattr(proxmox, "requests", Down)
    assert proxmox.guests() is None


def test_macchina_nuova_non_si_tocca(api):
    proxmox.guests()
    res = shell.connect("vm-nuova", "root")
    assert res["status"] == "error" and "hosts.yaml" in res["detail"]
    assert shell.run_command("vm-nuova", "root", "ls")["status"] == "error"


def test_vmid_di_opnsense_trovato_da_proxmox(api, monkeypatch):
    monkeypatch.setattr(ops, "subprocess", FakeSSH())
    proxmox.guests()
    open_root("pve")
    assert shell.run_command("pve", "root", "qm stop 100")["status"] == "denied"
    assert shell.run_command("pve", "root", "qm status 100")["status"] == "ok"


def test_elenca_macchine(api):
    out = machines.describe()["state"]
    assert "OPNsense" in out and "da abilitare in hosts.yaml" in out and "non si ferma mai" in out


# ---------------- vie d'ingresso ----------------

def test_container_da_pct_exec_sul_nodo(lab, monkeypatch):
    fake = FakeSSH()
    monkeypatch.setattr(ops, "subprocess", fake)
    open_root("ct1")
    assert fake.calls[0][-1] == "pct status 102" and fake.calls[0][-2] == "root@10.0.0.200"     # prova sul nodo
    assert shell.run_command("ct1", "root", "ls -la /root")["status"] == "ok"
    cmd = fake.calls[-1]
    assert cmd[-2] == "root@10.0.0.200" and cmd[-1] == "pct exec 102 -- sh -c 'ls -la /root'"
    assert "id_jarvis_root" in cmd[2]


def test_virgolette_non_escono_dal_container(lab, monkeypatch):
    fake = FakeSSH()
    monkeypatch.setattr(ops, "subprocess", fake)
    open_root("ct1")
    cid = shell.run_command("ct1", "root", "echo 'x'; touch /tmp/y")["confirm_id"]
    confirmations.confirm(cid, "voice", "voce")
    assert fake.calls[-1][-1] == "pct exec 102 -- sh -c 'echo '\"'\"'x'\"'\"'; touch /tmp/y'"


def test_vm_con_chiave_ssh(lab, monkeypatch):
    fake = FakeSSH()
    monkeypatch.setattr(ops, "subprocess", fake)
    open_root("vm1")
    assert fake.calls[0][-2:] == ["root@10.0.0.41", "true"]
    shell.run_command("vm1", "root", "df -h")
    assert fake.calls[-1][-2:] == ["root@10.0.0.41", "df -h"]


def test_vm_senza_chiave_usa_l_agente_qemu(lab, monkeypatch):
    def answer(line):
        if line == "true":
            return 255, "Permission denied"
        if line.startswith("qm guest exec"):
            return 0, json.dumps({"exitcode": 0, "exited": 1, "out-data": "Filesystem  Size\n"})
        return 0, ""
    fake = FakeSSH(answer)
    monkeypatch.setattr(ops, "subprocess", fake)
    res = shell.connect("vm1", "root")
    assert "agente QEMU" in confirmations.list_pending()[0]["detail"]
    confirmations.confirm(res["confirm_id"], "voice", "voce")
    confirmations.confirm(res["confirm_id"], "voice", "voce")
    out = shell.run_command("vm1", "root", "df -h")
    assert out["status"] == "ok" and "Filesystem" in out["state"]
    assert fake.calls[-1][-2:] == ["root@10.0.0.200", "qm guest exec 104 --timeout 55 -- sh -c 'df -h'"]


def test_vm_senza_niente_lo_dice_e_non_chiede_conferme(lab, monkeypatch, actions_log):
    monkeypatch.setattr(ops, "subprocess", FakeSSH(lambda line: (255, "no")))
    res = shell.connect("vm1", "root")
    assert res["status"] == "error" and "qemu-guest-agent" in res["detail"] and "prepara-chiave-root" in res["detail"]
    assert confirmations.list_pending() == []
    assert any("NO_ROUTE" in line for line in actions_log())


def test_agente_qemu_esito_non_zero(lab, monkeypatch):
    def answer(line):
        if line == "true":
            return 255, "no"
        if line.startswith("qm guest exec"):
            return 0, json.dumps({"exitcode": 2, "err-data": "ls: impossibile"})
        return 0, ""
    monkeypatch.setattr(ops, "subprocess", FakeSSH(answer))
    open_root("vm1")
    res = shell.run_command("vm1", "root", "ls /nulla")
    assert res["status"] == "error" and "impossibile" in res["detail"]


# ---------------- never_stop in config ----------------

def _never_stop(jroot, value):
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    if value is None:
        data["jarvis"].pop("never_stop", None)
    else:
        data["jarvis"]["never_stop"] = value
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()


def test_senza_chiave_vale_opnsense(jroot):
    _never_stop(jroot, None)
    assert rules.never_stop("OPN-sense") and not rules.never_stop("nodo1")


def test_stefano_puo_togliere_la_regola(jroot):
    _never_stop(jroot, [])
    assert not rules.never_stop("opnsense")
    _never_stop(jroot, ["opnsense", "nas"])
    assert rules.never_stop("NAS") and rules.never_stop("opnsense")


def test_valore_strano_vale_il_default(jroot):
    _never_stop(jroot, "niente")
    assert rules.never_stop("opnsense")


# ---------------- dashboard ----------------

def test_api_macchine(api, fake_ha):
    with TestClient(webapp.create_app()) as c:
        assert c.get("/api/machines").status_code == 401
        d = c.get("/api/machines", headers=H).json()
    assert {"machines", "terminal"} <= set(d) and any(m["name"] == "OPNsense" for m in d["machines"])


# ---------------- trovati dalla prova di mutazione ----------------

def _hosts(jroot, **changes):
    data = yaml.safe_load((jroot / "config" / "hosts.yaml").read_text())
    for name, extra in changes.items():
        data["hosts"][name].update(extra)
    (jroot / "config" / "hosts.yaml").write_text(yaml.safe_dump(data))
    settings.reset()


def test_vm_con_agente_qemu_forzato(lab, monkeypatch):
    _hosts(lab, vm1={"root_via": "qemu-agent"})
    fake = FakeSSH(lambda line: (0, json.dumps({"exitcode": 0, "out-data": "ok"})) if "guest exec" in line else (0, ""))
    monkeypatch.setattr(ops, "subprocess", fake)
    open_root("vm1")
    assert fake.calls[0][-2:] == ["root@10.0.0.200", "qm agent 104 ping"]          # mai SSH diretto
    assert shell.run_command("vm1", "root", "uptime")["state"] == "ok"


def test_agente_qemu_forzato_che_non_risponde(lab, monkeypatch):
    _hosts(lab, vm1={"root_via": "qemu-agent"})
    monkeypatch.setattr(ops, "subprocess", FakeSSH(lambda line: (1, "no")))
    res = shell.connect("vm1", "root")
    assert res["status"] == "error" and "agente QEMU" in res["detail"] and confirmations.list_pending() == []


def test_container_con_nodo_che_rifiuta_la_chiave(lab, monkeypatch):
    monkeypatch.setattr(ops, "subprocess", FakeSSH(lambda line: (255, "Permission denied")))
    res = shell.connect("ct1", "root")
    assert res["status"] == "error" and "pct exec" in res["detail"] and confirmations.list_pending() == []


def test_nodo_con_nome_proxmox_diverso(lab):
    _hosts(lab, pve={"node_name": "proxmox-a"}, ct1={"guest": {"node": "proxmox-a", "vmid": 102, "type": "ct"}})
    assert shell.plan("ct1") == {"via": "pct", "node": "pve", "vmid": 102}
    _hosts(lab, ct1={"guest": {"node": "inesistente", "vmid": 102, "type": "ct"}})
    assert shell.plan("ct1")["via"] == "ssh"                    # senza nodo noto non si inventa una strada


def test_host_che_non_e_un_nodo_non_fa_da_nodo(lab):
    _hosts(lab, nodo1={"node_name": "pve-falso"}, ct1={"guest": {"node": "pve-falso", "vmid": 102, "type": "ct"}})
    assert shell.plan("ct1")["via"] == "ssh"


def test_never_stop_nullo_vale_il_default(jroot):
    _never_stop(jroot, None)
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    data["jarvis"]["never_stop"] = None
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()
    assert rules.never_stop("opnsense")
