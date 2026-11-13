"""Accesso ai server a due livelli. Il livello massimo di ogni host sta in hosts.yaml: il modello non può cambiarlo.

limited: l'agente vincolato, come ops.py (un comando è un'operazione dell'agente).
root:    una sessione aperta da una conferma high, a tempo (15 minuti), solo in RAM: un riavvio del servizio la chiude.
         Dentro, partono subito solo le letture della lista breve (READ_ONLY: ls, cat, df, systemctl status,
         journalctl, qm list e simili, una sola parte, niente shell). Tutto il resto chiede conferma: una (medium), due
         se è distruttivo (high). confirm_destructive: false porta anche i distruttivi a una conferma sola.
Vie d'ingresso per root: SSH con la chiave dedicata (host e VM); container dal nodo Proxmox con pct exec, senza
installare niente; VM senza chiave ma con l'agente QEMU con qm guest exec dal nodo. Se una VM non ha né l'una né
l'altro, lo si dice e si propone la preparazione.
Su ciò che non si ferma mai (rules.never_stop) vale solo la lista delle letture, a qualunque livello e senza eccezioni.
"""
import collections
import json
import re
import shlex
import threading
import time

from jarvis import audit, events, ops, proxmox, settings
from jarvis.policy import confirmations, rules
from jarvis.policy.redact import redact

MAX_COMMAND = 2000
COMMAND_TIMEOUT = 60
ACCESS = ("limited", "root", "both")

_lock = threading.Lock()
_sessions: dict[str, float] = {}    # host -> istante di scadenza
_routes: dict[str, dict] = {}       # host -> via d'ingresso scelta all'apertura
TERMINAL: collections.deque = collections.deque(maxlen=30)     # per chi apre l'HUD dopo

_WORD = r"(?<![\w.-])(?:{})(?![\w-])"
DESTRUCTIVE = re.compile("|".join(_WORD.format(p) for p in (
    r"rm\s+(?:\S+\s+)*?(?:-\w*[rf]\w*|--recursive|--force|--no-preserve-root)",
    r"mkfs(?:\.\w+)?", r"dd", r"wipefs", r"shred", r"fdisk", r"sfdisk", r"sgdisk", r"parted", r"truncate",
    r"shutdown", r"reboot", r"poweroff", r"halt", r"(?:tel)?init\s+[0-6s]", r"kexec",
    r"systemctl\s+(?:\S+\s+)*?(?:poweroff|reboot|halt|kexec|isolate|rescue|emergency)",
    r"(?:qm|pct)\s+(?:stop|shutdown|destroy|reset|reboot|suspend|rollback|restore|migrate)",
    r"pvecm", r"vzdump", r"zpool\s+(?:destroy|labelclear|export|detach|remove)", r"zfs\s+(?:destroy|rollback)",
    r"lvremove", r"vgremove", r"pvremove", r"mdadm",
    r"iptables\s+(?:\S+\s+)*?(?:-F|--flush|-X)", r"ip6tables\s+(?:\S+\s+)*?(?:-F|--flush|-X)", r"nft\s+flush",
    r"ufw\s+(?:disable|reset)", r"pfctl\s+(?:\S+\s+)*?-[Fd]\w*",
    r"passwd", r"chpasswd", r"usermod", r"userdel", r"groupdel", r"visudo", r"crontab\s+-r", r"authorized_keys",
    r"chmod\s+-R", r"chown\s+-R", r"find\s+.*-(?:delete|exec)",
    # comandi nascosti o verso altre macchine: non si possono leggere, quindi valgono come distruttivi
    r"base64", r"xxd", r"eval", r"exec", r"source", r"xargs", r"ssh", r"scp", r"rsync", r"sshpass", r"curl", r"wget",
    r"(?:ba|da|z)?sh\s+(?:-\w+\s+)*-\w*c", r"(?:python\d?|perl|ruby|php|node)\b",
))
    + r"|\|\s*(?:\S*/)?(?:ba|da|z)?sh\b|\$[({]|\$IFS|`|>\s*/dev/|>\s*/etc/|>\s*/boot/")

# Letture che partono subito in sessione root, e le uniche forme ammesse su ciò che non si ferma mai. Un comando solo,
# argomenti senza caratteri della shell. Comandi che con certi argomenti cambiano il sistema (ip, ifconfig, hostname,
# date, ss -K, journalctl --vacuum) hanno solo le forme di lettura.
_ARG = r"(?:\s+[\w./:=@%+,-]+)*\s*"
READ_ONLY = re.compile(
    r"(?:uptime|whoami|id|hostname(?:\s+-[IfAs])?|date(?:\s+\+[\w%:-]+)?|top\s+-b\s+-n\s*1|ifconfig(?:\s+-a)?"
    r"|ip\s+(?:-[46s]\s+)*(?:a|addr|address|r|route|link|n|neigh)(?:\s+(?:show|list)(?:\s+[\w.:-]+)*)?)\s*"
    r"|(?:ls|cat|head|tail|grep|wc|du|df|lsblk|free|ps|uname|netstat|sockstat|ping\s+-c\s*\d+|pfctl\s+-s\w*"
    r"|ss(?![^\n]*\s-\w*K)"
    r"|journalctl(?![^\n]*--(?:vacuum|rotate|flush|sync|relinquish|setup-keys|update-catalog))"
    r"|systemctl\s+(?:status|is-active|is-enabled|is-failed|list-units|list-timers|show)"
    r"|service\s+[\w.@-]+\s+status|docker\s+(?:ps|images|logs)|qm\s+(?:status|config|list|pending)"
    r"|pct\s+(?:status|config|list)|pvesh\s+get|zpool\s+(?:status|list)|zfs\s+list)" + _ARG)
_READ_ONLY = READ_ONLY


def _plain(command: str) -> str:
    """Toglie virgolette e barre: r\\eboot e 'reboot' vanno riconosciuti come reboot."""
    return re.sub(r"[\"'\\]", "", command)


def _cfg() -> dict:
    return settings.get().config.get("server_access") or {}


def session_seconds() -> int:
    return int(_cfg().get("root_session_minutes", 15)) * 60


def confirm_destructive() -> bool:
    return _cfg().get("confirm_destructive", True) is not False     # solo un false esplicito lo spegne


def access_of(host: str) -> str:
    value = ops.host_info(host).get("access", "limited")
    return value if value in ACCESS else "limited"


def root_allowed(host: str) -> bool:
    return access_of(host) in ("root", "both")


def _never_stop_vm(text: str) -> bool:
    ids = set((settings.get().config.get("jarvis") or {}).get("never_stop_vmids") or []) | proxmox.never_stop_vmids()
    return any(re.search(rf"\b(?:qm|pct)\s+(?!status\b|config\b|list\b|pending\b)\S+\s+(?:.*\s)?{int(i)}\b", text) for i in ids)


def is_read_only(command: str) -> bool:
    text = _plain(command)
    return bool(READ_ONLY.fullmatch(text)) and not DESTRUCTIVE.search(text)


def classify(host: str, command: str) -> str:
    """'deny', 'run' (lettura della lista), 'medium' o 'high'. Legge il comando pulito, non decide mai il modello."""
    text = _plain(command)
    read_only = is_read_only(command)
    if (rules.never_stop(host) or rules.never_stop(text)) and not read_only:
        return "deny"
    if _never_stop_vm(text):
        return "deny"
    if read_only:
        return "run"
    return "high" if DESTRUCTIVE.search(text) and confirm_destructive() else "medium"


# ---------------- vie d'ingresso ----------------

def _node_host(node: str | None) -> str | None:
    """Il nodo Proxmox di un guest, come si chiama in hosts.yaml (nome uguale, o node_name)."""
    for name, h in settings.get().hosts.items():
        if h.get("node") and (name == node or h.get("node_name") == node):
            return name
    return None


def plan(host: str) -> dict:
    """Come si entra come root: {"via": "ssh"|"pct"|"qga", "node", "vmid"}. Per una VM con root_via: auto si prova
    prima SSH, poi l'agente QEMU (probe)."""
    g = ops.host_info(host).get("guest") or {}
    node, vmid = _node_host(g.get("node")), g.get("vmid")
    if g.get("type") == "ct" and node and vmid:
        return {"via": "pct", "node": node, "vmid": int(vmid)}
    if g.get("type") == "vm" and node and vmid and ops.host_info(host).get("root_via") == "qemu-agent":
        return {"via": "qga", "node": node, "vmid": int(vmid)}
    return {"via": "ssh", "node": node, "vmid": vmid, "vm": g.get("type") == "vm"}


def _exec(host: str, command: str, route: dict, timeout: int = COMMAND_TIMEOUT) -> tuple[bool, str]:
    key = settings.get().ssh_root_key
    if route["via"] == "ssh":
        return ops._ssh(host, command, timeout=timeout, user=ops.host_info(host).get("user_root", "root"), key=key)
    node_user = ops.host_info(route["node"]).get("user_root", "root")
    inner = shlex.quote(command)
    if route["via"] == "pct":
        return ops._ssh(route["node"], f"pct exec {route['vmid']} -- sh -c {inner}", timeout=timeout, user=node_user, key=key)
    ok, out = ops._ssh(route["node"], f"qm guest exec {route['vmid']} --timeout {max(5, timeout - 5)} -- sh -c {inner}",
                       timeout=timeout, user=node_user, key=key)
    try:
        data = json.loads(out)
    except ValueError:
        return False, out
    return ok and data.get("exitcode") == 0, (str(data.get("out-data", "")) + str(data.get("err-data", ""))).strip() or "(nessun output)"


def probe(host: str) -> dict | str:
    """Prima di chiedere la conferma: la via d'ingresso funziona? Una VM senza chiave prova l'agente QEMU.
    Restituisce la via o il motivo per cui non c'è."""
    route = plan(host)
    if route["via"] == "pct":
        ok, _ = _exec(route["node"], f"pct status {route['vmid']}", {"via": "ssh"}, timeout=15)
        return route if ok else f"il nodo {route['node']} non accetta la chiave root: serve per pct exec"
    if route["via"] == "qga":
        ok, _ = _exec(route["node"], f"qm agent {route['vmid']} ping", {"via": "ssh"}, timeout=15)
        return route if ok else f"l'agente QEMU della VM {route['vmid']} non risponde"
    if not route.get("vm"):
        return route                     # host normale: come prima, l'errore arriva al primo comando
    ok, _ = _exec(host, "true", route, timeout=15)
    if ok:
        return route
    if route["node"] and route["vmid"]:
        ok, _ = _exec(route["node"], f"qm agent {route['vmid']} ping", {"via": "ssh"}, timeout=15)
        if ok:
            return {"via": "qga", "node": route["node"], "vmid": int(route["vmid"])}
    return (f"{host} non ha né la chiave root SSH né l'agente QEMU. Preparazione: tools/prepara-chiave-root.sh e la "
            f"riga in /root/.ssh/authorized_keys della VM, oppure qemu-guest-agent installato e abilitato in Proxmox")


# ---------------- sessioni ----------------

def _purge() -> None:
    now = time.time()
    for host in [h for h, t in _sessions.items() if now >= t]:
        del _sessions[host]
        audit.log(f"{host}:root", "sessione", "system", "ROOT_EXPIRED")


def list_sessions() -> list[dict]:
    with _lock:
        _purge()
        return [{"host": h, "expires": t} for h, t in _sessions.items()]


def _open(host: str) -> bool:
    with _lock:
        _purge()
        return host in _sessions


def _push() -> None:
    events.publish_threadsafe({"type": "root_sessions", "items": list_sessions()})


def _tell_voice(by: str, text: str) -> None:
    """Se l'ultima conferma non è della voce di Jarvis (prova, Mark LV) il modello non vede il risultato: glielo dice il bus."""
    if by != "voce":
        events.publish_threadsafe(events.ev("result", text, source="ops"))


def connect(host: str, level: str, by: str = "voce") -> dict:
    if not ops.host_info(host):
        if any(g["name"] == host for g in proxmox.guests() or []):
            return ops._error(host, "connetti", "è su Proxmox ma non è abilitata: resta limited senza operazioni finché "
                                                "Stefano non la aggiunge in hosts.yaml")
        return ops._error(host, "connetti", f"host sconosciuto. Host disponibili: {', '.join(settings.get().hosts) or 'nessuno'}")
    if level == "limited":
        return {"status": "ok", "entity": host, "action": "connetti",
                "state": f"livello limited, agente vincolato. Operazioni: {', '.join(ops.host_info(host).get('ops') or [])}"}
    if level != "root":
        return ops._denied(host, "connetti")
    if not root_allowed(host):
        audit.log(f"{host}:root", "sessione", by, "DENIED")
        return {**ops._denied(host, "connetti"), "detail": f"{host} non consente root: va cambiato in hosts.yaml"}
    if _open(host):
        return {"status": "ok", "entity": host, "action": "connetti", "state": "sessione root già aperta"}
    if not settings.get().ssh_root_key.exists():
        return ops._error(host, "connetti", "manca la chiave root: va creata con tools/prepara-chiave-root.sh")
    route = probe(host)
    if isinstance(route, str):
        audit.log(f"{host}:root", "sessione", by, "NO_ROUTE")
        return ops._error(host, "connetti", route)

    def run(confirmed_by=None):
        with _lock:
            _sessions[host] = time.time() + session_seconds()
            _routes[host] = route
        audit.log(f"{host}:root", "sessione", confirmed_by or by, "ROOT_OPEN")
        _push()
        text = f"Sessione root aperta su {host} per {session_seconds() // 60} minuti"
        _tell_voice(confirmed_by or by, text)
        return {"status": "ok", "entity": host, "action": "connetti", "state": text}

    via = {"ssh": "SSH", "pct": f"pct exec dal nodo {route.get('node')}", "qga": f"agente QEMU dal nodo {route.get('node')}"}
    return confirmations.add(f"{host}: sessione root", "connetti", "high", by, run,
                             detail=f"{session_seconds() // 60} minuti di comandi come root su {host} ({via[route['via']]})")


def close(host: str, by: str = "voce") -> dict:
    with _lock:
        was_open = _sessions.pop(host, None) is not None
    if not was_open:
        return ops._error(host, "chiudi", "nessuna sessione root aperta")
    audit.log(f"{host}:root", "sessione", by, "ROOT_CLOSED")
    _push()
    return {"status": "ok", "entity": host, "action": "chiudi", "state": "sessione root chiusa"}


# ---------------- comandi ----------------

def _terminal(host: str, level: str, command: str, ok: bool, out: str) -> None:
    row = {"type": "terminal", "ts": time.strftime("%H:%M:%S"), "host": host, "level": level,
           "command": command, "ok": ok, "output": out}
    TERMINAL.append(row)
    events.publish_threadsafe(row)


def _limited(host: str, command: str, by: str) -> dict:
    # Niente shell: la riga è un'operazione dell'agente e passa dagli stessi controlli di server_op.
    parts = command.split()
    if len(parts) > 3:
        return ops._denied(host, "esegui_comando")
    res = ops.server_op(host, *parts, by=by)
    if res["status"] in ("ok", "error"):
        _terminal(host, "limited", command, res["status"] == "ok", redact(res.get("state") or res.get("detail") or ""))
    return res


def _run_root(host: str, command: str, by: str) -> dict:
    shown = redact(command)
    if not _open(host):                 # la conferma può arrivare quando la sessione è già scaduta
        audit.log(f"{host}:root", shown[:200], by, "DENIED")
        return {**ops._denied(host, "esegui_comando"), "detail": "sessione root scaduta"}
    ok, out = _exec(host, command, _routes.get(host) or plan(host))
    out = redact(out)
    audit.log(f"{host}:root", shown[:200], by, "OK" if ok else "FAIL")
    _terminal(host, "root", shown, ok, out)
    if ok:
        return {"status": "ok", "entity": host, "action": "esegui_comando", "state": out}
    return ops._error(host, "esegui_comando", out)


def run_command(host: str, level: str, command: str, by: str = "voce") -> dict:
    command = (command or "").strip()
    shown = redact(command)
    if not ops.host_info(host):
        return ops._error(host, "esegui_comando", "host sconosciuto")
    if not command or len(command) > MAX_COMMAND:
        return ops._error(host, "esegui_comando", "comando vuoto o troppo lungo")
    if level == "limited":
        return _limited(host, command, by)
    denied = {**ops._denied(host, "esegui_comando")}
    if level != "root" or not root_allowed(host):
        audit.log(f"{host}:{str(level)[:10]}", shown[:200], by, "DENIED")
        return {**denied, "detail": f"{host} non consente root: va cambiato in hosts.yaml"}
    if not _open(host):
        audit.log(f"{host}:root", shown[:200], by, "DENIED")
        return {**denied, "detail": "nessuna sessione root aperta su questo host"}
    verdict = classify(host, command)
    if verdict == "deny":
        audit.log(f"{host}:root", shown[:200], "regola-mai-fermare", "DENIED")
        return {**denied, "detail": "le regole non lo consentono: questa macchina non si ferma mai"}
    if verdict == "run":
        return _run_root(host, command, by)

    def run(confirmed_by=None):
        res = _run_root(host, command, confirmed_by or by)
        _tell_voice(confirmed_by or by, f"{host}: comando root {res['status']}\n{res.get('state') or res.get('detail') or ''}")
        return res
    return confirmations.add(f"{host}: root: {shown[:60]}", "esegui_comando", verdict, by, run, detail=shown)
