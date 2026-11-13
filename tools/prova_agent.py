"""Prova vera dell'agent dei computer (fuori da pytest): il programma vero contro il server vero, in HTTPS.

Server in questo processo su 127.0.0.1:8443 con una CA temporanea; l'agent in un processo a parte, con le azioni
sostituite da un'eco (qui non c'è Windows né macOS). Controlla: abbinamento, certificato verificato (una CA diversa
viene rifiutata), comando e risposta, revoca (l'agent si ferma da solo). Nessun dato vero: JARVIS_ROOT temporaneo.
Uso: venv/bin/python tools/prova_agent.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="prova-agent-"))
KEY = "chiave-prova-agent"


def openssl(*args):
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def make_ca(name):
    d = TMP / name
    d.mkdir()
    openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout",
            str(d / "ca.key"), "-out", str(d / "ca.crt"), "-days", "1", "-subj", f"/CN={name}")
    return d


def main():
    ca, other = make_ca("ca"), make_ca("altra")
    openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout",
            str(TMP / "srv.key"), "-out", str(TMP / "srv.csr"), "-subj", "/CN=127.0.0.1")
    (TMP / "ext").write_text("subjectAltName=IP:127.0.0.1\n")
    openssl("x509", "-req", "-in", str(TMP / "srv.csr"), "-CA", str(ca / "ca.crt"), "-CAkey", str(ca / "ca.key"),
            "-CAcreateserial", "-out", str(TMP / "srv.crt"), "-days", "1", "-extfile", str(TMP / "ext"))

    root = TMP / "root"
    for d in ("config", "state", "logs"):
        (root / d).mkdir(parents=True)
    for f in ("config.yaml", "hosts.yaml", "entities.yaml"):
        shutil.copy(REPO / "config" / f, root / "config" / f)
    os.environ.update(JARVIS_ROOT=str(root), DASHBOARD_KEY=KEY, HA_TOKEN="finto")
    sys.path.insert(0, str(REPO))
    import uvicorn
    from jarvis import pcs
    from jarvis.web.app import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8443, ssl_keyfile=str(TMP / "srv.key"),
                                           ssl_certfile=str(TMP / "srv.crt"), log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.1)

    def agent_dir(name, cafile):
        d = TMP / name
        d.mkdir()
        shutil.copy(REPO / "agent/pc/jarvis_agent.py", d)
        shutil.copy(cafile, d / "ca.crt")
        (d / "server.txt").write_text("https://127.0.0.1:8443\n")
        return d

    def code():
        return pcs.new_code("prova")["code"]

    ok = True

    def check(what, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("OK   " if cond else "FAIL ") + what)

    # 1. una CA diversa: l'abbinamento non parte
    bad = agent_dir("agent-altra-ca", other / "ca.crt")
    r = subprocess.run([sys.executable, "jarvis_agent.py", "--enroll", code(), "--name", "falso"], cwd=bad,
                       capture_output=True, text=True, timeout=30)
    check("CA diversa rifiutata (certificato non verificato)", r.returncode != 0 and "CERTIFICATE_VERIFY_FAILED" in r.stderr)

    # 2. abbinamento vero
    good = agent_dir("agent", ca / "ca.crt")
    r = subprocess.run([sys.executable, "jarvis_agent.py", "--enroll", code(), "--name", "pc-prova"], cwd=good,
                       capture_output=True, text=True, timeout=30)
    check("abbinamento con codice", r.returncode == 0 and (good / "token.txt").exists())
    check("token leggibile solo dall'utente", oct((good / "token.txt").stat().st_mode & 0o777) == "0o600")

    # 3. ciclo: azioni sostituite da un'eco
    wrapper = ("import jarvis_agent as a\n"
               "a.do = lambda act, arg: (True, f'eseguito {act} {arg}', None)\n"
               "a.loop()\n")
    proc = subprocess.Popen([sys.executable, "-c", wrapper], cwd=good, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    for _ in range(50):
        if any(p["online"] for p in pcs.list_pcs()):
            break
        time.sleep(0.2)
    check("agent collegato (long-poll)", any(p["online"] for p in pcs.list_pcs()))
    t0 = time.time()
    res = pcs.request("comando", "Get-Date", "pc-prova", by="prova")
    check(f"comando eseguito e risposta tornata in {time.time() - t0:.2f} s",
          res["status"] == "ok" and "eseguito comando Get-Date" in res["state"])
    res = pcs.request("programma", "Termius", "pc-prova", by="prova")
    check("secondo comando sulla stessa connessione", res["status"] == "ok")

    # 4. revoca: l'agent riceve 401 e si ferma da solo
    pcs.revoke(pcs.list_pcs()[0]["id"], "prova")
    try:
        proc.wait(timeout=40)
        stopped = True
    except subprocess.TimeoutExpired:
        proc.kill()
        stopped = False
    check("revocato: l'agent si ferma", stopped and "revocato" in proc.stderr.read())

    log = (root / "logs" / "actions.log").read_text()
    check("registro: abbinamento, comandi, revoca",
          all(w in log for w in ("PC_ENROLLED", "computer:pc-prova", "PC_REVOKED")))
    server.should_exit = True
    shutil.rmtree(TMP, ignore_errors=True)
    print("PROVA AGENT:", "VERDE" if ok else "ROSSA")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
