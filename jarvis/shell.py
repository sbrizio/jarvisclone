"""Accesso ai server a due livelli. Il livello massimo di ogni host sta in hosts.yaml: il modello non può cambiarlo.

limited: l'agente vincolato, come ops.py (un comando è un'operazione dell'agente).
root:    una sessione aperta da una conferma high, a tempo, solo in RAM: un riavvio del servizio la chiude.
         Dentro, i comandi normali partono subito. Quelli distruttivi chiedono conferma high (confirm_destructive).
Su ciò che non si ferma mai (rules.NEVER_STOP) vale solo la lista delle letture, a qualunque livello e senza eccezioni.

shortcut: i distruttivi si riconoscono da una lista di forme note più quelle che nascondono il comando (base64, eval,
$(...)): uno script già sull'host passa come comando normale. Il freno vero è che la sessione la apre Stefano.
"""
import collections
import re
import threading
import time

from jarvis import audit, events, ops, settings
from jarvis.policy import confirmations, rules
from jarvis.policy.redact import redact

MAX_COMMAND = 2000
COMMAND_TIMEOUT = 60
ACCESS = ("limited", "root", "both")

_lock = threading.Lock()
_sessions: dict[str, float] = {}    # host -> istante di scadenza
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

# Le uniche forme ammesse su ciò che non si ferma mai: un comando di lettura, una sola parte, niente shell.
_READ_ONLY = re.compile(r"(?:uptime|hostname|date|whoami|df|free|ps|top\s+-b\s+-n\s*1|ls|cat|head|tail|grep|wc|ping\s+-c\s*\d+"
                        r"|ip\s+(?:a|addr|r|route|link)(?:\s+show)?|ifconfig|netstat|sockstat|pfctl\s+-s\w*|service\s+\S+\s+status"
                        r"|systemctl\s+status|qm\s+(?:status|config|list)|pct\s+(?:status|config|list))(?:\s+[\w./:=@%+,-]+)*\s*")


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
    ids = (settings.get().config.get("jarvis") or {}).get("never_stop_vmids") or []
    return any(re.search(rf"\b(?:qm|pct)\s+(?!status\b|config\b|list\b|pending\b)\S+\s+(?:.*\s)?{int(i)}\b", text) for i in ids)


def classify(host: str, command: str) -> str:
    """'deny', 'confirm' o 'run'. Legge il comando pulito, non decide mai il modello."""
    text = _plain(command)
    read_only = bool(_READ_ONLY.fullmatch(text)) and not DESTRUCTIVE.search(text)
    if (rules.never_stop(host) or rules.never_stop(text)) and not read_only:
        return "deny"
    if _never_stop_vm(text):
        return "deny"
    return "confirm" if DESTRUCTIVE.search(text) else "run"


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

    def run(confirmed_by=None):
        with _lock:
            _sessions[host] = time.time() + session_seconds()
        audit.log(f"{host}:root", "sessione", confirmed_by or by, "ROOT_OPEN")
        _push()
        text = f"Sessione root aperta su {host} per {session_seconds() // 60} minuti"
        _tell_voice(confirmed_by or by, text)
        return {"status": "ok", "entity": host, "action": "connetti", "state": text}

    return confirmations.add(f"{host}: sessione root", "connetti", "high", by, run,
                             detail=f"{session_seconds() // 60} minuti di comandi come root su {host}")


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
    s = settings.get()
    ok, out = ops._ssh(host, command, timeout=COMMAND_TIMEOUT, user=ops.host_info(host).get("user_root", "root"),
                       key=s.ssh_root_key)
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
    if verdict == "confirm" and confirm_destructive():
        def run(confirmed_by=None):
            res = _run_root(host, command, confirmed_by or by)
            _tell_voice(confirmed_by or by, f"{host}: comando root {res['status']}\n{res.get('state') or res.get('detail') or ''}")
            return res
        return confirmations.add(f"{host}: root: {shown[:60]}", "esegui_comando", "high", by, run, detail=shown)
    return _run_root(host, command, by)
