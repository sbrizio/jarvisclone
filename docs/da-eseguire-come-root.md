# Comandi da eseguire a mano (bloccati dai permessi)

## Permessi di Claude Code (finale-v2.md, punto 1)

La modifica di `.claude/settings.json` è stata bloccata dal controllo dei permessi. Non serve per proseguire.
Per consentire tutti i comandi Bash, lasciando intatti i `deny` su `.env` e `.ssh/`:

```bash
cd /opt/jarvis-v2 && python3 -c "import json;p='.claude/settings.json';d=json.load(open(p));d['permissions']['allow'].insert(0,'Bash');json.dump(d,open(p,'w'),indent=2)"
```

## Chiavi condivise in chat (v3, blocco 1)

Scrivere `.env.keys` è bloccato dal controllo dei permessi (`.env.*`). Lo script genera chiavi nuove senza leggere
`.env`, le salva in `/root/jarvis-chiavi-nuove.txt` e riavvia il servizio:

```bash
sudo /opt/jarvis-v2/tools/rigenera-chiavi.sh
```

Dopo: aggiorna `CLIENT_KEY` in Mark LV, riapri la dashboard con `?key=<nuova>` e "Ricorda questo dispositivo".
I dispositivi già ricordati restano validi: revoca dalla dashboard quelli che non riconosci.
