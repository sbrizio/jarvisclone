"""Agente Jarvis (bash, gira come root sugli host) e generatore degli installatori.

Lo script AGENT è identico a quello del v1: esegue solo le operazioni del gruppo consentito per l'host
(/etc/jarvis-agent.allowed) e viene raggiunto via SSH con una chiave vincolata (command=, from=, restrict).

Uso:  JARVIS_ROOT=/opt/jarvis-v2 venv/bin/python agent/make_installers.py
Scrive installers/<host>.sh (fuori da git). Legge config/config.yaml, config/hosts.yaml, .ssh/id_jarvis.pub.
"""
import os
from pathlib import Path

import yaml

AGENT = r'''#!/bin/bash
# Jarvis agent: esegue SOLO le operazioni elencate qui sotto.
# Viene chiamato via SSH con una chiave vincolata: non esiste una shell libera.
set -u
DIR=/opt/jarvis-scripts
LOG=/var/log/jarvis-agent.log
ALLOWED=" $(cat /etc/jarvis-agent.allowed 2>/dev/null) "
read -r OP A1 A2 A3 EXTRA <<< "${SSH_ORIGINAL_COMMAND:-}"
echo "$(date '+%F %T') ${SSH_ORIGINAL_COMMAND:-}" >> "$LOG"
export DEBIAN_FRONTEND=noninteractive

valid_name() { [[ "$1" =~ ^[a-z0-9_-]{1,40}$ ]]; }
valid_hash() { [[ "$1" =~ ^[0-9a-f]{64}$ ]]; }

group="$OP"
case "$OP" in
  install-script|run-script|schedule-script|unschedule-script|list-scripts) group=script ;;
  service-restart) group=service ;;
esac
if [[ "$ALLOWED" != *" $group "* ]]; then
  echo "operazione non consentita su questo host: $OP"; exit 1
fi
[ -z "${EXTRA:-}" ] || { echo "troppi parametri"; exit 2; }

case "$OP" in
  status)
    echo "host: $(hostname)"; uptime -p
    df -h / | awk 'NR==2{print "disco /: "$3" usati su "$2" ("$5")"}'
    free -m | awk 'NR==2{print "RAM: "$3" MB usati su "$2" MB"}' ;;
  apt-check)
    apt-get update -qq >/dev/null 2>&1
    n=$(apt list --upgradable 2>/dev/null | tail -n +2 | wc -l)
    echo "aggiornamenti disponibili: $n"
    apt list --upgradable 2>/dev/null | tail -n +2 | cut -d/ -f1 | head -20 ;;
  apt-upgrade|apt-full-upgrade)
    sub=upgrade; [ "$OP" = apt-full-upgrade ] && sub=full-upgrade
    apt-get update -qq
    apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$sub" 2>&1 | tail -15
    rc=${PIPESTATUS[0]}
    [ -f /var/run/reboot-required ] && echo "ATTENZIONE: serve un riavvio"
    exit $rc ;;
  list-scripts)
    echo "script installati:"; ls "$DIR" 2>/dev/null | sed -n 's/\.sh$//p'
    echo "pianificazioni:"; ls /etc/cron.d 2>/dev/null | sed -n 's/^jarvis-//p' ;;
  install-script)
    valid_name "$A1" && valid_hash "$A2" || { echo "parametri non validi"; exit 2; }
    install -d -m 700 "$DIR"
    tmp=$(mktemp); head -c 65537 > "$tmp"
    [ "$(stat -c %s "$tmp")" -le 65536 ] || { rm -f "$tmp"; echo "script troppo grande"; exit 3; }
    [ "$(sha256sum "$tmp" | cut -d' ' -f1)" = "$A2" ] || { rm -f "$tmp"; echo "contenuto diverso da quello approvato: rifiutato"; exit 3; }
    install -m 700 -o root -g root "$tmp" "$DIR/$A1.sh"; rm -f "$tmp"
    echo "$A2" > "$DIR/$A1.sha256"
    echo "installato: $DIR/$A1.sh" ;;
  run-script)
    valid_name "$A1" || { echo "nome non valido"; exit 2; }
    f="$DIR/$A1.sh"; [ -f "$f" ] || { echo "script inesistente"; exit 4; }
    [ "$(sha256sum "$f" | cut -d' ' -f1)" = "$(cat "$DIR/$A1.sha256" 2>/dev/null)" ] || { echo "script modificato dopo l'approvazione: rifiutato"; exit 5; }
    timeout 600 "$f" 2>&1 | tail -20
    rc=${PIPESTATUS[0]}
    echo "codice di uscita: $rc"; exit $rc ;;
  schedule-script)
    valid_name "$A1" || { echo "nome non valido"; exit 2; }
    [ -f "$DIR/$A1.sh" ] || { echo "script inesistente"; exit 4; }
    [[ "$A2" =~ ^[0-9]{1,2}$ && "$A3" =~ ^[0-9]{1,2}$ ]] && (( 10#$A2 < 60 && 10#$A3 < 24 )) || { echo "orario non valido"; exit 2; }
    echo "$((10#$A2)) $((10#$A3)) * * * root SSH_ORIGINAL_COMMAND=\"run-script $A1\" /usr/local/sbin/jarvis-agent >> /var/log/jarvis-$A1.log 2>&1" > "/etc/cron.d/jarvis-$A1"
    chmod 644 "/etc/cron.d/jarvis-$A1"
    printf 'pianificato ogni giorno alle %02d:%02d\n' "$((10#$A3))" "$((10#$A2))" ;;
  unschedule-script)
    valid_name "$A1" || { echo "nome non valido"; exit 2; }
    rm -f "/etc/cron.d/jarvis-$A1"; echo "pianificazione rimossa: $A1" ;;
  diag)
    case "$A1" in
      servizi)  systemctl --failed --no-pager; echo; systemctl list-units --type=service --state=running --no-pager | head -40 ;;
      errori)   journalctl -p err -b -n 40 --no-pager ;;
      log)      [[ "$A2" =~ ^[a-zA-Z0-9@._-]{1,60}$ ]] || { echo "nome servizio non valido"; exit 2; }
                journalctl -u "$A2" -n 50 --no-pager ;;
      stato-servizio) [[ "$A2" =~ ^[a-zA-Z0-9@._-]{1,60}$ ]] || { echo "nome servizio non valido"; exit 2; }
                systemctl status "$A2" --no-pager -l | head -40 ;;
      porte)    ss -tulpn ;;
      rete)     ip -br addr; echo; ip route; echo; cat /etc/resolv.conf ;;
      disco)    df -h; echo; lsblk 2>/dev/null ;;
      processi) ps aux --sort=-%cpu | head -15 ;;
      ping)     [[ "$A2" =~ ^[a-zA-Z0-9.-]{1,253}$ ]] || { echo "destinazione non valida"; exit 2; }
                ping -c 3 -W 2 "$A2" ;;
      docker)   if command -v docker >/dev/null; then docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Image}}'; else echo "docker non presente"; fi ;;
      *)        echo "diagnosi disponibili: servizi errori log stato-servizio porte rete disco processi ping docker"; exit 2 ;;
    esac ;;
  service-restart)
    [[ "$A1" =~ ^[a-zA-Z0-9@._-]{1,60}$ ]] || { echo "nome servizio non valido"; exit 2; }
    systemctl restart "$A1" && echo "servizio $A1: $(systemctl is-active "$A1")" ;;
  *)
    echo "operazione sconosciuta"; exit 1 ;;
esac
'''

INSTALLER = r'''#!/bin/bash
set -e
command -v sshd >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server; }
cat > /usr/local/sbin/jarvis-agent <<'AGENT_EOF'
__AGENT__
AGENT_EOF
chown root:root /usr/local/sbin/jarvis-agent
chmod 755 /usr/local/sbin/jarvis-agent
echo "__ALLOWED__" > /etc/jarvis-agent.allowed
chmod 644 /etc/jarvis-agent.allowed
install -d -m 700 /root/.ssh
AK=/root/.ssh/authorized_keys
touch "$AK"; chmod 600 "$AK" 2>/dev/null || true
sed -i --follow-symlinks '/ jarvis-gateway$/d' "$AK"
echo 'restrict,from="__FROM__",command="/usr/local/sbin/jarvis-agent" __PUBKEY__ jarvis-gateway' >> "$AK"
systemctl enable --now ssh >/dev/null 2>&1 || true
echo "Jarvis agent installato su $(hostname). Operazioni consentite: __ALLOWED__"
'''


def build_installer(allowed_ops: list[str], pubkey: str, src_ip: str) -> str:
    return (INSTALLER.replace("__AGENT__", AGENT.strip())
            .replace("__ALLOWED__", " ".join(allowed_ops))
            .replace("__PUBKEY__", pubkey)
            .replace("__FROM__", src_ip))


def main(root: Path) -> None:
    cfg = yaml.safe_load(open(root / "config" / "config.yaml"))
    src_ip = cfg["jarvis"]["host"]
    hosts = yaml.safe_load(open(root / "config" / "hosts.yaml"))["hosts"]
    pub = (root / ".ssh" / "id_jarvis.pub").read_text().split()
    pubkey = f"{pub[0]} {pub[1]}"
    out_dir = root / "installers"
    out_dir.mkdir(exist_ok=True)
    for name, h in hosts.items():
        allowed = h.get("ops", [])
        path = out_dir / f"{name}.sh"
        path.write_text(build_installer(allowed, pubkey, src_ip))
        print(f"creato {path}  ->  {' '.join(allowed)}")


if __name__ == "__main__":
    main(Path(os.environ.get("JARVIS_ROOT") or Path(__file__).resolve().parent.parent))
