"""Agente bash (jarvis-agent) eseguito davvero, ma in una copia con i percorsi di sistema spostati in una
cartella temporanea. Mai provate operazioni che cambiano la macchina (apt, service-restart valido)."""
import hashlib
import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("make_installers", ROOT / "agent" / "make_installers.py")
mi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mi)

SYSTEM_PATHS = ("/opt/jarvis-scripts", "/var/log/jarvis-agent.log", "/etc/jarvis-agent.allowed", "/etc/cron.d")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="serve bash")


@pytest.fixture
def agent(tmp_path):
    base = tmp_path / "agente"
    base.mkdir()
    text = mi.AGENT
    for p in SYSTEM_PATHS:
        assert p in text, f"percorso {p} non più nell'agente: aggiornare il test"
    text = (text.replace("/opt/jarvis-scripts", str(base / "scripts"))
            .replace("/var/log/jarvis-agent.log", str(base / "agent.log"))
            .replace("/etc/jarvis-agent.allowed", str(base / "allowed"))
            .replace("/etc/cron.d", str(base / "cron.d")))
    for p in SYSTEM_PATHS:
        assert p not in text
    (base / "cron.d").mkdir()
    script = base / "jarvis-agent"
    script.write_text(text)

    def run(command, allowed="status diag script service apt-check", stdin=None):
        (base / "allowed").write_text(allowed + "\n")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SSH_ORIGINAL_COMMAND": command}
        return subprocess.run(["bash", str(script)], input=stdin, capture_output=True, text=True, env=env, timeout=30)

    run.base = base
    return run


def test_operazione_non_consentita(agent):
    r = agent("apt-upgrade", allowed="status")
    assert r.returncode == 1 and "non consentita" in r.stdout
    r = agent("service-restart ssh", allowed="status diag")
    assert r.returncode == 1 and "non consentita" in r.stdout
    r = agent("bash -c id")
    assert r.returncode == 1


def test_comando_vuoto_e_sconosciuto(agent):
    assert agent("").returncode == 1
    r = agent("status", allowed="")
    assert r.returncode == 1


def test_troppi_parametri(agent):
    r = agent("diag log ncpa extra altro")
    assert r.returncode == 2 and "troppi parametri" in r.stdout


def test_registro_di_ogni_chiamata(agent):
    agent("status")
    agent("apt-upgrade", allowed="status")
    log = (agent.base / "agent.log").read_text().splitlines()
    assert log[0].endswith(" status") and log[1].endswith(" apt-upgrade")


def test_status(agent):
    r = agent("status")
    assert r.returncode == 0 and "host:" in r.stdout


@pytest.mark.parametrize("command", ["diag log ncpa;reboot", "diag stato-servizio $(id)", "diag ping a;b",
                                     "diag sconosciuta", "service-restart ../../x;id"])
def test_parametri_non_validi(agent, command):
    assert agent(command).returncode == 2


def test_script_nome_e_hash(agent):
    assert agent("install-script Nome_Maiusc " + "0" * 64, stdin="echo").returncode == 2
    assert agent("install-script ok nonhash", stdin="echo").returncode == 2
    r = agent("install-script ok " + "0" * 64, stdin="#!/bin/bash\necho ciao\n")
    assert r.returncode == 3 and "diverso da quello approvato" in r.stdout
    assert not (agent.base / "scripts" / "ok.sh").exists()


@pytest.mark.skipif(os.geteuid() != 0, reason="install -o root richiede root")
def test_script_ciclo_completo(agent):
    content = "#!/bin/bash\necho ciao dallo script\n"
    sha = hashlib.sha256(content.encode()).hexdigest()
    r = agent(f"install-script prova {sha}", stdin=content)
    assert r.returncode == 0, r.stdout
    r = agent("run-script prova")
    assert r.returncode == 0 and "ciao dallo script" in r.stdout and "codice di uscita: 0" in r.stdout

    # modificato dopo l'approvazione: rifiutato
    (agent.base / "scripts" / "prova.sh").write_text(content + "echo aggiunta\n")
    r = agent("run-script prova")
    assert r.returncode == 5 and "modificato" in r.stdout

    assert agent("schedule-script prova 60 3").returncode == 2
    assert agent("schedule-script prova 5 24").returncode == 2
    r = agent("schedule-script prova 5 3")
    assert r.returncode == 0 and "03:05" in r.stdout
    cron = (agent.base / "cron.d" / "jarvis-prova").read_text()
    assert cron.startswith("5 3 * * * root SSH_ORIGINAL_COMMAND=\"run-script prova\"")
    assert "prova" in agent("list-scripts").stdout
    agent("unschedule-script prova")
    assert not (agent.base / "cron.d" / "jarvis-prova").exists()


def test_run_script_inesistente(agent):
    assert agent("run-script nessuno").returncode == 4


def test_installatore_generato():
    out = mi.build_installer(["status", "diag"], "ssh-ed25519 AAAAchiave", "10.0.0.230")
    assert 'restrict,from="10.0.0.230",command="/usr/local/sbin/jarvis-agent" ssh-ed25519 AAAAchiave jarvis-gateway' in out
    assert 'echo "status diag" > /etc/jarvis-agent.allowed' in out
    assert mi.AGENT.strip() in out
    assert "__" not in out.replace("__AGENT__", "")  # nessun segnaposto rimasto


def test_generatore_scrive_in_installers(jroot):
    mi.main(jroot)
    files = sorted(p.name for p in (jroot / "installers").iterdir())
    assert files == ["nodo1.sh", "pve.sh"]
    assert 'from="10.0.0.230"' in (jroot / "installers" / "pve.sh").read_text()
