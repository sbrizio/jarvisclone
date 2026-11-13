"""Elenco delle macchine: quelle di hosts.yaml più quelle che Proxmox conosce.

Una macchina che compare su Proxmox e non sta in hosts.yaml resta "limited" senza operazioni: si vede, ma non si
tocca finché Stefano non la aggiunge. Il livello di ognuna lo decide solo hosts.yaml.
"""
from jarvis import proxmox, settings, shell
from jarvis.policy import rules


def _match(info: dict, g: dict) -> bool:
    guest = info.get("guest") or {}
    return guest.get("vmid") is not None and int(guest["vmid"]) == g["vmid"]


def inventory() -> list[dict]:
    hosts = settings.get().hosts
    sessions = {s["host"]: s["expires"] for s in shell.list_sessions()}
    rows = {}
    for name, h in hosts.items():
        g = h.get("guest") or {}
        rows[name] = {"name": name, "address": h.get("address"), "access": shell.access_of(name),
                      "ops": h.get("ops") or [], "origin": "hosts.yaml", "kind": "nodo" if h.get("node") else g.get("type"),
                      "vmid": g.get("vmid"), "node": g.get("node"), "status": None,
                      "root_until": sessions.get(name), "never_stop": rules.never_stop(name)}
    listed = proxmox.guests()
    for g in listed or []:
        known = next((n for n, h in hosts.items() if _match(h, g)), None)
        if known:
            rows[known].update(status=g["status"], node=g["node"], vmid=g["vmid"])
            continue
        name = g["name"] if g["name"] not in rows else f"{g['name']}-{g['vmid']}"
        rows[name] = {"name": name, "address": None, "access": "limited", "ops": [], "origin": "proxmox",
                      "kind": g["type"], "vmid": g["vmid"], "node": g["node"], "status": g["status"],
                      "root_until": None, "never_stop": rules.never_stop(g["name"]), "new": True}
    return list(rows.values())


def describe() -> dict:
    """Per lo strumento elenca_macchine: righe brevi."""
    rows = inventory()
    lines = []
    for r in rows:
        bits = [r["name"], r["kind"] or "host", f"livello {r['access']}"]
        if r["status"]:
            bits.append(r["status"])
        if r.get("new"):
            bits.append("nuova: da abilitare in hosts.yaml")
        if r["never_stop"]:
            bits.append("non si ferma mai: solo letture")
        if r["root_until"]:
            bits.append("sessione root aperta")
        lines.append(", ".join(str(b) for b in bits))
    note = "" if proxmox.configured() else " (API di Proxmox non configurata: solo hosts.yaml)"
    return {"status": "ok", "entity": "macchine", "action": "elenca", "state": "\n".join(lines) + note}
