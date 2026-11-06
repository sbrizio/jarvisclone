# Comandi da eseguire a mano (bloccati dai permessi)

## Permessi di Claude Code (finale-v2.md, punto 1)

La modifica di `.claude/settings.json` è stata bloccata dal controllo dei permessi. Non serve per proseguire.
Per consentire tutti i comandi Bash, lasciando intatti i `deny` su `.env` e `.ssh/`:

```bash
cd /opt/jarvis-v2 && python3 -c "import json;p='.claude/settings.json';d=json.load(open(p));d['permissions']['allow'].insert(0,'Bash');json.dump(d,open(p,'w'),indent=2)"
```
