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

## Blocco 2 · HTTPS e interfaccia: fatto
- Caddy 2.6.2 (apt) con `deploy/Caddyfile` → `/etc/caddy/Caddyfile`: 443 con CA interna per 192.168.1.230
  (`default_sni`, il client che usa l'IP non manda SNI), inoltra a 127.0.0.1:8000 con WebSocket; 80 serve solo
  `/ca` e `/ca.crt`, il resto 308 verso HTTPS. Verificato con curl e la CA scaricata (`--cacert`).
- Cookie dietro proxy verificato dal vivo su un'istanza di prova: `HttpOnly; SameSite=strict; Secure`
  (uvicorn si fida di X-Forwarded-Proto da 127.0.0.1, Caddy lo manda).
- La unit del repo ascolta solo su 127.0.0.1; quella installata resta su 0.0.0.0 fino alla consegna (blocco 8),
  perché il kiosk e Mark LV oggi usano ancora `http://…:8000`.
- `/ca` (guida per iPhone, iPad, Mac, Windows, Orange Pi con certutil), manifest, icone (`tools/icone.py`, PNG senza
  librerie), meta per iOS, Wake Lock durante la sessione (`voice.js`), pulsante PARLA grande su telefono
  (`voice.talk()`: un tocco apre audio e microfono e sveglia Jarvis), layout per 1024×600 senza scorrere.
- `tools/collaudo_hud.py` ora prova 6 misure (anche Orange Pi e tablet nei due versi); tutte OK.
- Test: `tests/test_https.py`. Istanza di prova: chiavi di prova, `JARVIS_ROOT` temporaneo, porta 8001.
