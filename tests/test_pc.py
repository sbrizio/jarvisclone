"""Blocco 5 del v3: agent dei computer. Abbinamento, revoca, coda dei comandi, rischi, scelta del computer, installatori."""
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from jarvis import house, pcs, settings
from jarvis.policy import confirmations
from jarvis.web import app as webapp
from jarvis.web import routes_pc
from tests.conftest import DASHBOARD_KEY

ROOT = Path(__file__).resolve().parent.parent
H = {"X-Jarvis-Key": DASHBOARD_KEY}
CASA = {"postazioni": {"scrivania": {"computer": {"nome": "pc-windows"}, "attiva": []}}}


@pytest.fixture(autouse=True)
def clean(jroot):
    pcs.clear()
    yield
    pcs.clear()


def enroll(name="pc-windows", system="windows"):
    code = pcs.new_code("dashboard")["code"]
    token = pcs.enroll(code, name, system)
    return token, pcs.check(token)


def agent(dev, answer=lambda c: (True, "fatto"), image=None):
    """Un agent finto in un thread: prende un comando e risponde."""
    seen = []

    def work():
        cmd = pcs.next_command(dev["id"], wait=5)
        if cmd:
            seen.append(cmd)
            ok, out = answer(cmd)
            pcs.deliver(dev, cmd["id"], ok, out, image)
    t = threading.Thread(target=work)
    t.start()
    return t, seen


def online(dev):
    pcs._seen[dev["id"]] = time.time()


# ---------------- abbinamento e revoca ----------------

def test_codice_una_volta_sola_e_solo_lo_sha256(jroot):
    code = pcs.new_code("dashboard")["code"]
    token = pcs.enroll(code, "PC Windows!", "windows")
    assert token and pcs.enroll(code, "altro", "mac") is None
    assert pcs.check(token)["name"] == "pcwindows"
    assert token not in (jroot / "state" / "pcs.json").read_text()


def test_codice_bruciato_dopo_5_tentativi():
    code = pcs.new_code("dashboard")["code"]
    for _ in range(5):
        assert pcs.enroll("000000" if code != "000000" else "111111", "x", "mac") is None
    assert pcs.enroll(code, "x", "mac") is None


def test_revoca(jroot):
    token, dev = enroll()
    assert pcs.revoke(dev["id"], "dashboard") and pcs.check(token) is None
    assert not pcs.revoke("abc", "dashboard")


def test_stesso_nome_sostituisce_il_vecchio():
    old, _ = enroll()
    new, _ = enroll()
    assert pcs.check(old) is None and pcs.check(new)


# ---------------- comandi ----------------

def test_comando_arriva_all_agent_e_torna_filtrato(actions_log):
    token, dev = enroll()
    online(dev)
    t, seen = agent(dev, lambda c: (True, "ok password=Sup3rS3gret0"))
    res = pcs.request("comando", "Get-Process", "pc-windows")
    t.join()
    assert seen[0]["action"] == "comando" and seen[0]["arg"] == "Get-Process"
    assert res["status"] == "ok" and "Sup3rS3gret0" not in res["state"]
    assert any("computer:pc-windows" in line and " OK " in line for line in actions_log())


def test_agent_scollegato():
    _, dev = enroll()
    res = pcs.request("programma", "notepad", "pc-windows")
    assert res["status"] == "error" and "non collegato" in res["detail"]


def test_esito_di_un_altro_computer_non_vale():
    _, a = enroll("pc-a")
    _, b = enroll("pc-b")
    online(a)
    out = {}
    t = threading.Thread(target=lambda: out.update(res=pcs.request("volume", "su", "pc-a")))
    t.start()
    cmd = pcs.next_command(a["id"], wait=5)
    assert not pcs.deliver(b, cmd["id"], True, "falso")
    assert pcs.deliver(a, cmd["id"], True, "vero")
    t.join()
    assert out["res"]["state"] == "vero"


@pytest.mark.parametrize("arg", ["Remove-Item -Recurse C:\\dati", "del /s /q C:\\x", "format D:", "rm -rf ~/x",
                                 "diskutil eraseDisk APFS x disk2", "Stop-Computer", "rd /s C:\\x", "shutdown /s"])
def test_distruttivi_due_conferme(arg):
    _, dev = enroll()
    online(dev)
    res = pcs.request("comando", arg, "pc-windows")
    assert res["status"] == "needs_confirmation" and res["risk"] == "high", arg


def test_spegni_sempre_high_anche_se_la_config_dice_low(jroot):
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    data["pc_agent"] = {"rischio": {"spegni": "low", "sospendi": "medium"}}
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()
    _, dev = enroll()
    online(dev)
    assert pcs.request("spegni", "", "pc-windows")["risk"] == "high"
    assert pcs.request("sospendi", "", "pc-windows")["risk"] == "medium"


def test_spegni_confermato_parte():
    _, dev = enroll()
    online(dev)
    cid = pcs.request("spegni", "", "pc-windows")["confirm_id"]
    confirmations.confirm(cid, "voice", "voce")
    t, seen = agent(dev)
    assert confirmations.confirm(cid, "voice", "voce")["status"] == "ok"
    t.join()
    assert seen[0]["action"] == "spegni"


@pytest.mark.parametrize("arg,expected", [("stefanoserver", "192.168.1.17"), ("nodo1", "10.0.0.12"),
                                          ("192.168.1.50", "192.168.1.50")])
def test_ssh_verso_host_alias_o_ip_di_casa(jroot, arg, expected):
    data = yaml.safe_load((jroot / "config" / "config.yaml").read_text())
    data["pc_agent"] = {"ssh_alias": {"stefanoserver": "192.168.1.17"}}
    (jroot / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    settings.reset()
    _, dev = enroll()
    online(dev)
    t, seen = agent(dev)
    pcs.request("ssh", arg, "pc-windows")
    t.join()
    assert seen[0]["arg"] == expected


@pytest.mark.parametrize("arg", ["8.8.8.8", "sconosciuto", "x; rm -rf /", "-oProxyCommand=calc"])
def test_ssh_verso_fuori_negato(arg):
    _, dev = enroll()
    online(dev)
    assert pcs.request("ssh", arg, "pc-windows")["status"] == "denied"


@pytest.mark.parametrize("arg", ["", "forte", "su; dir", "1000"])
def test_volume_solo_valori_noti(arg):
    _, dev = enroll()
    online(dev)
    assert pcs.request("volume", arg, "pc-windows")["status"] == "error"


def test_azione_sconosciuta():
    assert pcs.request("formatta", "", "pc")["status"] == "error"


# ---------------- quale computer ----------------

def test_postazione_attiva_sceglie_il_computer(jroot):
    (jroot / "config" / "casa.yaml").write_text(yaml.safe_dump(CASA))
    _, a = enroll("pc-windows")
    _, b = enroll("mac", "mac")
    online(a)
    online(b)
    assert "quale computer" in pcs.resolve("")
    house.ACTIVE["postazione"] = "scrivania"
    assert pcs.resolve("")["name"] == "pc-windows"
    assert pcs.resolve("mac")["name"] == "mac"


def test_un_solo_collegato_e_quello():
    _, a = enroll("pc-windows")
    enroll("mac", "mac")
    online(a)
    assert pcs.resolve("")["name"] == "pc-windows"


def test_nessun_computer():
    assert "agent" in pcs.resolve("")


# ---------------- API ----------------

@pytest.fixture
def client(jroot, fake_ha):
    (jroot / "state" / "ca.crt").write_text("-----BEGIN CERTIFICATE-----\nFINTA\n-----END CERTIFICATE-----\n")
    with TestClient(webapp.create_app()) as c:
        yield c


def test_api_abbinamento_coda_e_revoca(client, monkeypatch):
    code = client.post("/api/pc/code", headers=H).json()["code"]
    assert client.post("/api/pc/code").status_code == 401
    assert client.post("/api/pc/enroll", json={"code": "999999" if code != "999999" else "111111"}).status_code == 403
    token = client.post("/api/pc/enroll", json={"code": code, "name": "mac", "os": "darwin"}).json()["token"]
    A = {"X-Jarvis-Agent": token}
    assert client.get("/api/pc/next").status_code == 401
    monkeypatch.setattr(pcs, "next_command", lambda dev_id, wait: None)      # niente attesa di 25 s nel test
    assert client.get("/api/pc/next", headers=A).status_code == 204
    pcs_list = client.get("/api/pcs", headers=H).json()
    assert pcs_list[0]["name"] == "mac" and pcs_list[0]["os"] == "mac"
    assert client.post("/api/pcs/revoke", json={"id": pcs_list[0]["id"]}, headers=H).json()["status"] == "ok"
    assert client.get("/api/pc/next", headers=A).status_code == 401


def test_risultato_sconosciuto_404(client):
    token, _ = enroll()
    r = client.post("/api/pc/result", json={"id": "nessuno", "ok": True}, headers={"X-Jarvis-Agent": token})
    assert r.status_code == 404


def test_screenshot_in_dashboard(client):
    token, dev = enroll()
    online(dev)
    t, _ = agent(dev, image="iVBORw0KGgo=")
    pcs.request("screenshot", "", "pc-windows")
    t.join()
    assert client.get("/api/pc/screenshot/pc-windows").status_code == 401
    r = client.get("/api/pc/screenshot/pc-windows", headers=H)
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")


def test_installatori(client, tmp_path):
    assert client.get("/api/pc/installer/windows").status_code == 401
    assert client.get("/api/pc/installer/linux", headers=H).status_code == 404
    win = client.get("/api/pc/installer/windows", headers=H).text
    assert win.startswith("$AGENT = @'\n") and "FINTA" in win and "$SERVER = 'https://10.0.0.230'" in win
    assert "Register-ScheduledTask" in win and "def loop()" in win
    mac = client.get("/api/pc/installer/mac", headers=H).text
    assert mac.startswith("#!/bin/bash\nAGENT=$(cat <<'JARVIS_AGENT_EOF'")
    script = tmp_path / "i.sh"
    script.write_text(mac)
    assert subprocess.run(["bash", "-n", str(script)]).returncode == 0
    # l'agent estratto dallo script è identico al file del repo
    agent_src = mac.split("<<'JARVIS_AGENT_EOF'\n", 1)[1].split("\nJARVIS_AGENT_EOF\n", 1)[0]
    assert agent_src == (ROOT / "agent/pc/jarvis_agent.py").read_text()


def test_agent_verifica_il_certificato(tmp_path):
    """L'agent si fida solo della CA di Jarvis: contesto TLS con verifica e nome dell'host."""
    ca = tmp_path / "ca.crt"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-keyout", str(tmp_path / "k"), "-out", str(ca), "-days", "1", "-subj", "/CN=prova"],
                   check=True, capture_output=True)
    src = (ROOT / "agent/pc/jarvis_agent.py").read_text()
    (tmp_path / "jarvis_agent.py").write_text(src)
    out = subprocess.run(["python3", "-c", "import ssl,jarvis_agent as a;"
                          "print(a.CTX.verify_mode == ssl.CERT_REQUIRED, a.CTX.check_hostname, a.SERVER)"],
                         cwd=tmp_path, capture_output=True, text=True)
    assert out.stdout.split() == ["True", "True", "https://192.168.1.230"], out.stderr


# ---------------- trovati dalla prova di mutazione ----------------

def test_revoca_con_id_parziale_non_tocca_niente():
    token, dev = enroll()
    assert not pcs.revoke(dev["id"][:6], "dashboard") and pcs.check(token)


def test_computer_che_non_risponde(monkeypatch, actions_log):
    _, dev = enroll()
    online(dev)
    monkeypatch.setattr(pcs, "RESULT_TIMEOUT", 0.2)
    res = pcs.request("programma", "notepad", "pc-windows")
    assert res["status"] == "error" and "non ha risposto" in res["detail"]
    assert any("TIMEOUT" in line for line in actions_log())


@pytest.mark.parametrize("action,arg", [("comando", "x" * 1001), ("comando", ""), ("programma", ""), ("ssh", "")])
def test_argomenti_mancanti_o_troppo_lunghi(action, arg):
    _, dev = enroll()
    online(dev)
    assert pcs.request(action, arg, "pc-windows")["status"] == "error"
    assert pcs._queues.get(dev["id"]) is None or pcs._queues[dev["id"]].empty()


def test_computer_sconosciuto_niente_in_coda():
    _, dev = enroll()
    online(dev)
    assert pcs.request("volume", "su", "altro")["status"] == "error"
    assert pcs._queues.get(dev["id"]) is None or pcs._queues[dev["id"]].empty()


def test_installatore_rifiuta_contenuti_che_chiudono_il_blocco(client, jroot, monkeypatch):
    (jroot / "state" / "ca.crt").write_text("x\n'@\nRemove-Item C:\\\n")
    with pytest.raises(ValueError):
        routes_pc.installer("windows")
    (jroot / "state" / "ca.crt").write_text("ok\n")
    monkeypatch.setattr(routes_pc, "AGENT_DIR", jroot)
    (jroot / "jarvis_agent.py").write_text("x\nJARVIS_AGENT_EOF\nrm -rf ~\n")
    with pytest.raises(ValueError):
        routes_pc.installer("mac")


def test_screenshot_assente_404(client):
    assert client.get("/api/pc/screenshot/nessuno", headers=H).status_code == 404
