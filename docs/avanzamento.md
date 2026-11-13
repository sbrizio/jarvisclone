# Avanzamento v3 (istruzioni: /opt/jarvis/docs/prompt di ripartenza.md)

Regole: niente `git push`; test verdi prima di ogni commit; il servizio in produzione cambia solo a collaudo verde;
`.claude/settings.json` resta fuori dai commit (lo cambia Stefano). Lo storico del v2 è in `docs/avanzamento-v2.md`.
Comandi bloccati dai permessi: `docs/da-eseguire-come-root.md`.

## Blocco 1 · Base: fatto
- Tag `v3-partenza` sullo stato del v2 (nessuna modifica da salvare, a parte `.claude/settings.json` di Stefano).
- Chiavi: la generazione diretta di `.env.keys` è bloccata dai permessi → `tools/rigenera-chiavi.sh` da lanciare
  come root (vedi da-eseguire-come-root.md). La unit carica `.env.keys` dopo `.env` (`EnvironmentFile=-`, facoltativo):
  finché lo script non gira valgono ancora le chiavi vecchie.
- Unit installata, riavvio pulito, `/api/health` ok, test verdi.
