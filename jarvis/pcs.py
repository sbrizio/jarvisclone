"""Agent dei computer di Stefano (Windows e Mac): registro, coda dei comandi, rischi.

L'agent si collega lui alla VM (HTTPS con la CA di Caddy, long-poll su /api/pc/next): sul computer non si apre nessuna
porta. Ogni computer ha un token suo, rilasciato con un codice monouso della dashboard; nel file (state/pcs.json) c'è
solo lo sha256; si revoca dalla dashboard. Le richieste arrivano solo dagli strumenti del modello o dalla dashboard:
le distruttive (spegnere, cancellare, formattare) chiedono due conferme a voce, il resto parte subito (config.yaml,
pc_agent.rischio). L'output del computer è un dato.
"""
import hashlib
import ipaddress
import json
import os
import queue
import re
import secrets
import threading
import time

from jarvis import audit, house, settings, shell
from jarvis.policy import confirmations
from jarvis.policy.redact import redact

ACTIONS = ("programma", "comando", "ssh", "spegni", "sospendi", "volume", "screenshot")
DEFAULT_RISK = {"programma": "low", "comando": "low", "ssh": "low", "spegni": "high", "sospendi": "low",
                "volume": "low", "screenshot": "low"}
ONLINE_SECONDS = 60          # un agent che non chiede comandi da un minuto è scollegato
RESULT_TIMEOUT = 75
MAX_ARG = 1000
PAIR_TTL, PAIR_TRIES = 300, 5
# Comandi distruttivi su Windows e Mac, oltre a quelli già noti della shell (rm -rf, dd, mkfs, shutdown, ...)
_WIN_DESTRUCTIVE = re.compile(
    r"(?i)(?<![\w-])(?:del|erase|rd|rmdir|format|diskpart|cipher\s+/w|remove-item|clear-disk|format-volume|"
    r"remove-partition|initialize-disk|stop-computer|restart-computer|bcdedit|reg\s+delete|remove-itemproperty|"
    r"diskutil\s+(?:erase\w*|zerodisk|partitiondisk|secureerase)|srm|vssadmin\s+delete|wmic\s+shadowcopy|"
    r"rm\s+-\w*[rf]\w*|logoff|shutdown|halt|reboot|pmset\s+sleepnow)(?![\w-])")
_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}")

_lock = threading.Lock()
_queues: dict[str, queue.Queue] = {}        # id dispositivo -> comandi in attesa di essere presi
_seen: dict[str, float] = {}                 # id dispositivo -> ultima richiesta dell'agent
_results: dict[str, dict] = {}               # id comando -> {"event", "res"}
_pair: dict = {}
SCREENSHOTS: dict[str, dict] = {}            # nome computer -> ultimo screenshot (base64, solo in RAM)


def _cfg() -> dict:
    return settings.get().config.get("pc_agent") or {}


def _path():
    return settings.get().state_dir / "pcs.json"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict) -> None:
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, _path())


# ---------------- registro e abbinamento ----------------

def new_code(by: str) -> dict:
    code = f"{secrets.randbelow(10 ** 6):06d}"
    with _lock:
        _pair.clear()
        _pair.update(code=code, expires=time.time() + PAIR_TTL, tries=0)
    audit.log("computer", "codice_abbinamento", by, "PAIR_CODE")
    return {"code": code, "expires": _pair["expires"]}


def enroll(code, name, system) -> str | None:
    name = re.sub(r"[^a-z0-9-]", "", str(name or "").lower())[:30] or "computer"
    system = "mac" if str(system).lower().startswith(("mac", "darwin")) else "windows"
    with _lock:
        live = _pair and time.time() < _pair["expires"]
        ok = bool(live) and secrets.compare_digest(str(code or ""), _pair["code"])
        if ok:
            _pair.clear()
        elif live:
            _pair["tries"] += 1
            if _pair["tries"] >= PAIR_TRIES:
                _pair.clear()
        if not ok:
            audit.log("computer", "abbinamento", "agent", "PAIR_FAILED")
            return None
        token = secrets.token_urlsafe(32)
        data = {h: d for h, d in _load().items() if d["name"] != name}      # stesso nome: sostituisce il vecchio
        data[_hash(token)] = {"name": name, "os": system, "created": time.time()}
        _save(data)
    audit.log(f"computer:{name}", "abbinamento", "agent", "PC_ENROLLED")
    return token


def check(token: str | None) -> dict | None:
    """Il computer di questo token, o None."""
    if not token:
        return None
    d = _load().get(_hash(token))
    return {**d, "id": _hash(token)[:12]} if d else None


def revoke(dev_id: str, by: str) -> bool:
    with _lock:
        data = _load()
        hit = [h for h in data if len(str(dev_id)) == 12 and h.startswith(str(dev_id))]
        for h in hit:
            audit.log(f"computer:{data.pop(h)['name']}", "revoca", by, "PC_REVOKED")
        if hit:
            _save(data)
    return bool(hit)


def online(dev_id: str) -> bool:
    return time.time() - _seen.get(dev_id, 0) < ONLINE_SECONDS


def list_pcs() -> list[dict]:
    return [{"id": h[:12], "name": d["name"], "os": d["os"], "online": online(h[:12]),
             "screenshot": SCREENSHOTS.get(d["name"], {}).get("ts")} for h, d in _load().items()]


# ---------------- lato agent ----------------

def next_command(dev_id: str, wait: float = 25) -> dict | None:
    _seen[dev_id] = time.time()
    q = _queues.setdefault(dev_id, queue.Queue())
    try:
        return q.get(timeout=wait)
    except queue.Empty:
        return None
    finally:
        _seen[dev_id] = time.time()


def deliver(dev: dict, cid: str, ok: bool, output: str, image: str | None = None) -> bool:
    with _lock:
        slot = _results.get(cid)
    if not slot or slot["dev"] != dev["id"]:
        return False
    if image:
        SCREENSHOTS[dev["name"]] = {"ts": time.time(), "png": image[:8_000_000]}
    slot["res"] = {"ok": bool(ok), "output": str(output or "")[-4000:]}
    slot["event"].set()
    return True


# ---------------- lato Jarvis ----------------

def resolve(computer: str | None) -> dict | str:
    """Il computer a cui mandare l'azione: quello nominato, poi la postazione attiva, poi l'unico collegato."""
    pcs = {d["name"]: {**d, "id": h[:12]} for h, d in _load().items()}
    if not pcs:
        return "nessun computer abbinato: va installato l'agent"
    name = str(computer or "").strip().lower()
    if not name:
        post = house.ACTIVE["postazione"]
        name = ((house.load()["postazioni"].get(post) or {}).get("computer") or {}).get("nome", "") if post else ""
    if name:
        return pcs.get(name) or f"computer sconosciuto. Abbinati: {', '.join(pcs)}"
    live = [p for p in pcs.values() if online(p["id"])]
    if len(live) == 1:
        return live[0]
    return f"quale computer? Collegati: {', '.join(p['name'] for p in live) or 'nessuno'}"


def _ssh_target(arg: str) -> str | None:
    alias = {str(k).lower(): str(v) for k, v in (_cfg().get("ssh_alias") or {}).items()}
    name = arg.strip().lower()
    hosts = settings.get().hosts
    if name in alias:
        return alias[name]
    if name in hosts:
        return str(hosts[name].get("address"))
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return None
    return str(ip) if ip.is_private else None


def risk(action: str, arg: str) -> str:
    table = {**DEFAULT_RISK, **(_cfg().get("rischio") or {})}
    level = table.get(action, "high")
    if action == "comando" and (shell.DESTRUCTIVE.search(shell._plain(arg)) or _WIN_DESTRUCTIVE.search(arg)):
        level = "high"                       # cancellare e formattare: sempre due conferme
    if action == "spegni":
        level = "high"
    return level if level in ("low", "medium", "high") else "high"


def _send(pc: dict, action: str, arg: str, by: str) -> dict:
    if not online(pc["id"]):
        audit.log(f"computer:{pc['name']}", action, by, "OFFLINE")
        return {"status": "error", "entity": pc["name"], "action": action, "detail": "agent non collegato (computer spento?)"}
    cid = secrets.token_hex(8)
    slot = {"event": threading.Event(), "res": None, "dev": pc["id"]}
    with _lock:
        _results[cid] = slot
    _queues.setdefault(pc["id"], queue.Queue()).put({"id": cid, "action": action, "arg": arg})
    done = slot["event"].wait(RESULT_TIMEOUT)
    with _lock:
        _results.pop(cid, None)
    shown = redact(arg)[:200]
    if not done:
        audit.log(f"computer:{pc['name']}", f"{action} {shown}", by, "TIMEOUT")
        return {"status": "error", "entity": pc["name"], "action": action, "detail": "il computer non ha risposto"}
    res = slot["res"]
    out = redact(res["output"])
    audit.log(f"computer:{pc['name']}", f"{action} {shown}", by, "OK" if res["ok"] else "FAIL")
    shell._terminal(pc["name"], "pc", f"{action} {shown}".strip(), res["ok"], out)
    return {"status": "ok" if res["ok"] else "error", "entity": pc["name"], "action": action,
            ("state" if res["ok"] else "detail"): out or "fatto"}


def request(action: str, arg: str = "", computer: str = "", by: str = "voce") -> dict:
    action, arg = str(action or "").strip().lower(), str(arg or "").strip()
    if action not in ACTIONS:
        return {"status": "error", "entity": "computer", "action": action, "detail": f"azioni: {', '.join(ACTIONS)}"}
    if len(arg) > MAX_ARG or (action in ("programma", "comando", "ssh") and not arg):
        return {"status": "error", "entity": "computer", "action": action, "detail": "argomento mancante o troppo lungo"}
    if action == "ssh":
        target = _ssh_target(arg)
        if not target:
            return {"status": "denied", "entity": "computer", "action": action,
                    "detail": "destinazione non conosciuta: un host di hosts.yaml, un alias in pc_agent.ssh_alias o un IP di casa"}
        arg = target
    if action == "volume" and not re.fullmatch(r"su|giù|giu|muto|\d{1,3}", arg):
        return {"status": "error", "entity": "computer", "action": action, "detail": "volume: su, giù, muto o 0-100"}
    pc = resolve(computer)
    if isinstance(pc, str):
        return {"status": "error", "entity": "computer", "action": action, "detail": pc}
    level = risk(action, arg)
    if level == "low":
        return _send(pc, action, arg, by)
    return confirmations.add(f"{pc['name']}: {action}", action, level, by,
                             lambda confirmed_by=None: _send(pc, action, arg, confirmed_by or by),
                             detail=redact(f"{action} {arg}".strip())[:300])


def clear() -> None:
    with _lock:
        _queues.clear()
        _seen.clear()
        _results.clear()
        _pair.clear()
        SCREENSHOTS.clear()
