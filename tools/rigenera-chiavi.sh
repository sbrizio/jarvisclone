#!/bin/bash
# Rigenera DASHBOARD_KEY e CLIENT_KEY (le vecchie erano nell'archivio di Mark LV condiviso in chat).
# Non legge né modifica .env: scrive .env.keys, che la unit carica dopo .env e quindi vince.
# Le chiavi nuove si leggono in /root/jarvis-chiavi-nuove.txt (solo root). Da lanciare come root.
set -euo pipefail
cd /opt/jarvis-v2
umask 077
d=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
c=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
printf 'DASHBOARD_KEY=%s\nCLIENT_KEY=%s\n' "$d" "$c" > .env.keys
chown jarvis:jarvis .env.keys
chmod 600 .env.keys
printf '# Chiavi nuove del %s\nDASHBOARD_KEY=%s\nCLIENT_KEY=%s\n' "$(date +%F)" "$d" "$c" > /root/jarvis-chiavi-nuove.txt
systemctl restart jarvis-v2
echo "Fatto. Chiavi in /root/jarvis-chiavi-nuove.txt; aggiorna Mark LV (CLIENT_KEY) e gli URL con &key=."
