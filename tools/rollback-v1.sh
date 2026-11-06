#!/bin/bash
# Torna al v1: ferma il v2 sulla 8000 e riaccende jarvis.service (mai toccato). Da eseguire come root sulla VM.
set -euo pipefail
systemctl disable --now jarvis-v2
systemctl enable --now jarvis
for _ in $(seq 1 30); do
  code=$(curl -s -m 2 -o /dev/null -w '%{http_code}' http://localhost:8000/ || true)
  [ "$code" = 200 ] && { echo "v1 attivo sulla 8000"; exit 0; }
  sleep 2
done
echo "il v1 non risponde sulla 8000: journalctl -u jarvis" >&2
exit 1
