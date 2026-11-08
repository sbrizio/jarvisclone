"""Operazioni sui server tramite l'agente (jarvis-agent), via SSH con chiave vincolata.

Doppio controllo: qui (host, operazione, parametri) e di nuovo sull'host (/etc/jarvis-agent.allowed).
Le operazioni lunghe girano in background e l'esito arriva sul bus degli eventi (source="ops").
"""
import hashlib
import re
import subprocess
import threading

from jarvis import audit, events, settings
from jarvis.policy import confirmations, rules

NAME_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
SERVICE_RE = re.compile(r"^[a-zA-Z0-9@._-]{1,60}$")
TARGET_RE = re.compile(r"^[a-zA-Z0-9@._-]{1,253}$")
MAX_SCRIPT = 64 * 1024
DIAG = {"servizi", "errori", "log", "stato-servizio", "porte", "rete", "disco", "processi", "ping", "docker"}
DIAG_WITH_TARGET = {"log", "stato-servizio", "ping"}

# operazione -> (gruppo in hosts.yaml, rischio, timeout in secondi, in background)
OPS = {
    "status":            ("status",           "low",    30,   False),
    "diag":              ("diag",             "low",    60,   False),
    "apt-check":         ("apt-check",        "low",    300,  True),
    "apt-upgrade":       ("apt-upgrade",      "high",   1800, True),
    "apt-full-upgrade":  ("apt-full-upgrade", "high",   1800, True),
    "service-restart":   ("service",          "high",   60,   False),
    "list-scripts":      ("script",           "low",    30,   False),
    "run-script":        ("script",           "high",   700,  True),
    "unschedule-script": ("script",           "medium", 30,   False),
}


def _hosts() -> dict:
    return settings.get().hosts


def host_info(host: str) -> dict:
    return _hosts().get(host) or {}


def describe_hosts() -> str:
    return "\n".join(f"- {n} ({h.get('address', '?')}) | {', '.join(h.get('ops', []))}"
                     + (" | root consentito" if h.get("access") in ("root", "both") else "")
                     for n, h in _hosts().items()) or "- nessuno"


def _allowed(host: str, group: str) -> bool:
    h = _hosts().get(host)
    return bool(h) and group in (h.get("ops") or [])


def _denied(host, op):
    return {"status": "denied", "entity": host, "action": op}


def _never_stop(host, op, *names):
    """Su queste macchine si legge soltanto. Da chiamare prima di ogni operazione che cambia qualcosa."""
    if not rules.never_stop(host, *names):
        return None
    audit.log(host, op, "regola-mai-fermare", "DENIED")
    return _denied(host, op)


def _error(host, op, detail):
    return {"status": "error", "entity": host, "action": op, "detail": detail}


def _ssh(host: str, line: str, stdin: str | None = None, timeout: int = 60, user: str | None = None,
         key=None) -> tuple[bool, str]:
    s = settings.get()
    h = _hosts()[host]
    # L'agente è nelle authorized_keys di root (chiave vincolata, vedi make_installers.py): limited non è un utente diverso.
    cmd = ["ssh", "-i", str(key or s.ssh_key), "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", f"UserKnownHostsFile={s.known_hosts}", "-o", "ConnectTimeout=8",
           f"{user or h.get('user_limited', 'root')}@{h['address']}", line]
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout + r.stderr).strip()[-4000:]
        return r.returncode == 0, out or "(nessun output)"
    except subprocess.TimeoutExpired:
        return False, f"tempo scaduto dopo {timeout} secondi"


def _run(host, line, label, timeout, background, stdin=None) -> dict:
    action = line.split()[0]

    def work():
        ok, out = _ssh(host, line, stdin, timeout)
        audit.log(label, action, "agente", "OK" if ok else "FAIL")
        return ok, out

    if not background:
        ok, out = work()
        if ok:
            return {"status": "ok", "entity": label, "action": action, "state": out}
        return _error(label, action, out)

    def bg():
        ok, out = work()
        events.publish_threadsafe(events.ev("result" if ok else "error",
                                            f"{label}: {'completato' if ok else 'FALLITO'}\n{out}",
                                            source="ops"))

    threading.Thread(target=bg, daemon=True).start()
    return {"status": "ok", "entity": label, "action": action,
            "state": "avviato in background, l'esito arriverà in dashboard"}


def server_op(host: str, op: str, arg: str = "", detail: str = "", by: str = "voce") -> dict:
    if host not in _hosts():
        return _error(host, op, f"host sconosciuto. Host disponibili: {', '.join(_hosts()) or 'nessuno'}")
    if op not in OPS:
        return _denied(host, op)
    group, risk, timeout, background = OPS[op]
    if not _allowed(host, group):
        return _denied(host, op)
    blocked = None if risk == "low" else _never_stop(host, op, arg, detail)
    if blocked:
        return blocked

    line, label = op, f"{host}: {op}"
    if op == "diag":
        if arg not in DIAG:
            return _error(host, op, f"diagnosi disponibili: {', '.join(sorted(DIAG))}")
        if arg in DIAG_WITH_TARGET:
            if not TARGET_RE.match(detail or ""):
                return _error(host, op, "manca il nome del servizio o la destinazione (parametro dettaglio)")
            line, label = f"diag {arg} {detail}", f"{host}: diagnosi {arg} {detail}"
        else:
            line, label = f"diag {arg}", f"{host}: diagnosi {arg}"
    elif op == "service-restart":
        if not SERVICE_RE.match(arg or ""):
            return _error(host, op, "nome del servizio non valido")
        line, label = f"service-restart {arg}", f"{host}: riavvia servizio {arg}"
    elif group == "script" and op != "list-scripts":
        if not NAME_RE.match(arg or ""):
            return _error(host, op, "nome script non valido")
        line, label = f"{op} {arg}", f"{host}: {op} {arg}"

    def run(_confirmed_by=None):
        return _run(host, line, label, timeout, background)

    if risk == "low":
        return run()
    return confirmations.add(label, op, risk, by, run)


def propose_script(host: str, name: str, description: str, content: str, by: str = "voce") -> dict:
    if not _allowed(host, "script"):
        return _denied(host, "install-script")
    blocked = _never_stop(host, "install-script", name)
    if blocked:
        return blocked
    if not NAME_RE.match(name or ""):
        return _error(host, "install-script", "nome non valido: solo minuscole, numeri, - e _")
    content = (content or "").replace("\r\n", "\n")
    if not content.startswith("#!"):
        content = "#!/bin/bash\nset -euo pipefail\n" + content
    if not content.endswith("\n"):
        content += "\n"
    data = content.encode()
    if len(data) > MAX_SCRIPT:
        return _error(host, "install-script", "script troppo grande")
    sha = hashlib.sha256(data).hexdigest()
    archive = settings.get().scripts_archive
    archive.mkdir(parents=True, exist_ok=True)
    (archive / f"{host}-{name}-{sha[:8]}.sh").write_text(content)
    label = f"{host}: installa script {name}"

    def run(_confirmed_by=None):
        return _run(host, f"install-script {name} {sha}", label, 60, False, stdin=content)

    # a voce Jarvis legge solo scopo e sha256 breve; il testo completo resta in dashboard (detail) e in logs/scripts
    res = confirmations.add(label, "install-script", "high", by, run,
                            detail=f"{description}\nsha256 {sha}\n\n{content}", ttl=300)
    return {**res, "scopo": description[:200], "sha256": sha[:8]}


def schedule_script(host: str, name: str, hour, minute, by: str = "voce") -> dict:
    if not _allowed(host, "script"):
        return _denied(host, "schedule-script")
    blocked = _never_stop(host, "schedule-script", name)
    if blocked:
        return blocked
    try:
        hour, minute = int(hour), int(minute)
    except (TypeError, ValueError):
        hour = minute = -1
    if not NAME_RE.match(name or "") or not (0 <= hour < 24 and 0 <= minute < 60):
        return _error(host, "schedule-script", "nome o orario non validi")
    label = f"{host}: pianifica {name} ogni giorno alle {hour:02d}:{minute:02d}"

    def run(_confirmed_by=None):
        return _run(host, f"schedule-script {name} {minute} {hour}", label, 30, False)

    return confirmations.add(label, "schedule-script", "high", by, run)
