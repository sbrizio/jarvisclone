#!/bin/bash
# Crea la chiave dedicata alle sessioni root di Jarvis e spiega come autorizzarla. La esegue Stefano, come root sulla VM.
#
# Sui server scelti, in /root/.ssh/authorized_keys, una riga con from=:   from="192.168.1.230" ssh-ed25519 AAAA... jarvis-root
# Dove serve la riga: sui nodi Proxmox (pve, pve2: da lì si entra anche nei container con pct exec) e sulle VM
# (linuxserver). Ai container (nodo1, nodo2, servizi) non serve niente. Una VM senza la riga si può usare con
# l'agente QEMU, se è installato e abilitato in Proxmox. Il livello è in config/hosts.yaml (oggi both su tutte).
# Per revocare: togli la riga.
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
