#!/bin/bash
# Crea la chiave dedicata alle sessioni root di Jarvis e spiega come autorizzarla. La esegue Stefano, come root sulla VM.
#
# Sui server scelti, in /root/.ssh/authorized_keys, una riga con from=:   from="192.168.1.230" ssh-ed25519 AAAA... jarvis-root
# Poi in config/hosts.yaml:  access: root  (o both)  su quel server, e riavvio del servizio. Per revocare: togli la riga.
set -euo pipefail
ROOT=/opt/jarvis-v2
KEY="$ROOT/.ssh/id_jarvis_root"
[ "$(id -u)" = 0 ] || { echo "da eseguire come root"; exit 1; }
[ -e "$KEY" ] && { echo "la chiave esiste già: non la tocco"; exit 1; }
ssh-keygen -q -t ed25519 -N '' -C jarvis-root -f "$KEY"
chown jarvis:jarvis "$KEY" "$KEY.pub"
chmod 600 "$KEY"
echo "Riga da aggiungere a /root/.ssh/authorized_keys sui server scelti:"
echo "from=\"192.168.1.230\" $(cat "$KEY.pub")"
