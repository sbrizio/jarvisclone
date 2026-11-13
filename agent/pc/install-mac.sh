#!/bin/bash
# Installatore dell'agent di Jarvis per Mac. Lo lancia Stefano dal Terminale, da utente normale:  bash install-mac.sh
# Cosa fa: copia l'agent in ~/Library/Application Support/JarvisAgent, lo abbina con il codice della dashboard e lo
# fa partire a ogni login (LaunchAgent). Serve python3 (se manca, macOS propone gli Strumenti da riga di comando).
# Al primo screenshot o comando macOS chiede i permessi (Registrazione schermo, Automazione): vanno concessi a python3.
set -euo pipefail
DIR="$HOME/Library/Application Support/JarvisAgent"
PLIST="$HOME/Library/LaunchAgents/it.jarvis.agent.plist"
PY=$(command -v python3) || { echo "python3 mancante: installa gli Strumenti da riga di comando (xcode-select --install)"; exit 1; }
mkdir -p "$DIR" "$HOME/Library/LaunchAgents"
printf '%s\n' "$AGENT" > "$DIR/jarvis_agent.py"
printf '%s\n' "$CA" > "$DIR/ca.crt"
printf '%s\n' "$SERVER" > "$DIR/server.txt"
read -rp "Nome di questo computer per Jarvis (invio = mac): " NAME
read -rp "Codice a 6 cifre (dashboard > Macchine > Computer > Codice per un computer): " CODE
"$PY" "$DIR/jarvis_agent.py" --enroll "$CODE" --name "${NAME:-mac}"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>it.jarvis.agent</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$DIR/jarvis_agent.py</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
</dict></plist>
PL
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Fatto: l'agent parte a ogni login. Per toglierlo: launchctl unload \"$PLIST\"; rm -rf \"$DIR\" \"$PLIST\""
