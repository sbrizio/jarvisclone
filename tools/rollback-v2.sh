#!/bin/bash
# Torna al v2 (tag v3-partenza) o di nuovo al v3. Da eseguire come root sulla VM.
#   tools/rollback-v2.sh        -> v2: codice del tag in /opt/jarvis-v2-rollback (git worktree), stessi dati
#                                  (JARVIS_ROOT=/opt/jarvis-v2), porta 8000 su tutte le interfacce come prima
#   tools/rollback-v2.sh --v3   -> v3: reinstalla deploy/jarvis-v2.service (porta 8000 solo in locale, dietro Caddy)
# Caddy resta acceso in entrambi i casi: HTTPS funziona anche col v2. La config del v3 è compatibile col v2 (le chiavi
# nuove il v2 le ignora). Il v1 ha il suo script: tools/rollback-v1.sh.
set -euo pipefail
REPO=/opt/jarvis-v2
OLD=/opt/jarvis-v2-rollback
UNIT=/etc/systemd/system/jarvis-v2.service
if [ "${1:-}" = "--v3" ]; then
  cp "$REPO/deploy/jarvis-v2.service" "$UNIT"
  want=v3
else
  [ -d "$OLD" ] || git -C "$REPO" worktree add --detach "$OLD" v3-partenza >/dev/null
  chgrp -R jarvis "$OLD"
  chmod -R g+rX,o-rwx "$OLD"
  sed -e "s|--app-dir /opt/jarvis-v2 --host 127.0.0.1|--app-dir $OLD --host 0.0.0.0|" "$REPO/deploy/jarvis-v2.service" > "$UNIT"
  grep -q -- "--app-dir $OLD" "$UNIT" || { echo "unit non riconosciuta: non cambio niente" >&2; cp "$REPO/deploy/jarvis-v2.service" "$UNIT"; exit 1; }
  want=v2
fi
systemctl daemon-reload
systemctl restart jarvis-v2
for _ in $(seq 1 30); do
  curl -s -m 2 http://localhost:8000/api/health | grep -q "\"$want\"" && { echo "$want attivo sulla 8000"; exit 0; }
  sleep 1
done
echo "$want non risponde sulla 8000: journalctl -u jarvis-v2" >&2
exit 1
