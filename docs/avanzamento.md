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

## Blocco 3 · Cervello: fatto
- Carattere: `persona` in config.yaml (amico competente, del tu, caldo e diretto, un po' d'ironia, risposta alla misura
  della domanda); nel prompt intento ed esempi, "mai la stessa formula due volte di fila", una sola domanda breve se
  la richiesta è ambigua. Stile per canale (`prompt.build("voce"|"chat")`).
- `config/casa.yaml` (BOZZA da controllare: stanze ricavate dai nomi delle entità) + `jarvis/house.py`: stanze,
  postazione scrivania (PC Windows 192.168.1.4, monitor, WoL, luci studio), scene salotto e buonanotte. Ogni passo di
  una scena è una richiesta normale (`hub.run_scene` → rules → conferme): una scena non salta mai le regole.
  Strumenti `attiva_scena`, `salva_scena` (state/scenes.json, salva e basta). Postazione attiva in `house.ACTIVE`.
  Da verificare: il pulsante WoL di HA è per il MAC 2C:56:DC:4B:1B:2F, non 10:7C:61:74:28:07.
- `config/profilo.md`: bozza compilata dal documento (710 caratteri al modello), da rivedere da Stefano.
- Memoria: strumento `dimentica`, `GET /api/memory` (profilo + tutte le note), `POST /api/memory/forget`.
- Conversazione condivisa (`brain/conversation.py`, in RAM): voce e chat scrivono lì; il prompt la mostra come dato
  (untrusted, senza la parola di conferma), la chat la usa come storia. Voce → chat → voce continua.
- Chat (`brain/chat.py`, `POST /api/chat`): router gratuito, stessi strumenti in formato OpenAI tranne
  `conferma_vocale`, `dormi`, `telecamera` (e comunque negati se chiamati); annullare sì. Eventi in tempo reale su /ws.
- Interfaccia: schede HUD / Chat / Casa / Macchine / Memoria (`static/app.js`, solo textContent), attese con Annulla
  in ogni scheda. Provata headless a 1280×720, 1024×600 e iPhone: nessun errore, niente scorrimento orizzontale.
- Test: `tests/test_cervello.py` (20). Non provato con un LLM vero: va nel collaudo (blocco 7).

## Blocco 4 · Macchine: fatto
- `jarvis/proxmox.py`: API di Proxmox in sola lettura (`PROXMOX_TOKEN` in .env, `utente@realm!nome=segreto`, ruolo
  PVEAuditor), cache 60 s, template esclusi. Senza token: solo hosts.yaml. `jarvis/machines.py` unisce hosts.yaml e
  Proxmox (per vmid): una macchina nuova compare come limited senza operazioni finché non entra in hosts.yaml.
  Strumento `elenca_macchine`, `GET /api/machines`, scheda Macchine con sessioni root (Chiudi) e terminale.
- hosts.yaml: `access: both` su tutte (scelta di Stefano), `guest: {node, vmid, type}` per VM e container.
- Vie d'ingresso root (`shell.plan/probe/_exec`): container con `pct exec` dal nodo (comando in `sh -c` con
  shlex.quote); VM con SSH root, e se la chiave non entra con l'agente QEMU (`qm guest exec`, esito JSON); se non c'è né
  l'una né l'altro Jarvis lo dice, propone la preparazione e non chiede conferme (`NO_ROUTE` nel registro).
- Regola nuova della sessione root: partono subito solo le letture di `shell.READ_ONLY` (ls, cat, df, systemctl status,
  journalctl, qm list e simili; ip/ifconfig/hostname/date/ss/journalctl solo nelle forme di lettura); tutto il resto
  chiede conferma: medium, high se distruttivo. `confirm_destructive: false` ora vuol dire una conferma sola, mai zero.
- never_stop: elenco in `config.yaml` (`jarvis.never_stop: [opnsense]`, default opnsense se la chiave manca; `[]` la
  toglie). I VMID delle macchine never_stop si ricavano anche dall'elenco di Proxmox.
- Test: `tests/test_macchine.py` (19), `tests/test_shell.py` aggiornato. Nessuna prova reale: mancano il token Proxmox e
  la chiave root (cose di Stefano).

## Blocco 5 · Agent Windows e Mac: fatto
- `agent/pc/jarvis_agent.py`: Python 3.10+, solo libreria standard; long-poll HTTPS verso `/api/pc/next` con la CA di
  Jarvis (`ca.crt` accanto), token per computer in `token.txt` (600). Azioni: programma, comando, ssh (`ssh://` →
  Termius o terminale), spegni, sospendi, volume, screenshot. 401 = revocato: si ferma.
- `jarvis/pcs.py` + `web/routes_pc.py`: codice monouso dalla dashboard (6 cifre, 5 minuti, 5 tentativi), solo sha256
  in `state/pcs.json`, revoca, coda per computer, esiti con redact e nel registro, screenshot solo in RAM. Rischi da
  `config.yaml` → `pc_agent.rischio`; spegni e i comandi che cancellano o formattano sempre high (due conferme a voce).
  SSH solo verso host di hosts.yaml, alias (`pc_agent.ssh_alias`: stefanoserver → 192.168.1.17) o IP privati.
- Quale computer: quello nominato, poi la postazione attiva di `casa.yaml`, poi l'unico collegato; altrimenti chiede.
- Strumento `computer`; installatori generati dalla dashboard con dentro agent, CA (`state/ca.crt`, copia pubblica
  della CA di Caddy) e indirizzo: Windows (winget + Utilità di pianificazione), Mac (LaunchAgent). Guida:
  `docs/agent-pc.md`. Wake on LAN resta il pulsante di HA (MAC da confermare).
- Test: `tests/test_pc.py` (37). Prova vera `tools/prova_agent.py`: VERDE. Non provato su Windows e Mac veri.

## Blocco 6 · Chiamate con i Comandi rapidi: fatto
- Verificato cosa permette iOS (fonti in `docs/comandi-rapidi.md`): nessun avvio da server; la notifica dell'app HA con
  la chiave `shortcut` avvia il Comando rapido al tocco. L'innesco "Notifica" senza tocco esiste solo in iOS 27 beta e
  non filtra: scartato per chiamate e messaggi.
- `jarvis/calls.py` + `ha.notify`: strumento `telefono` (chiama, messaggio, timer); solo i contatti di
  `config/rubrica.yaml` (vuota: li abilita Stefano); testo con redact, al massimo 300 caratteri; timer 1-600 minuti;
  servizio notify solo `mobile_app_*` da `config.yaml` → `chiamate.notify` (DA RIEMPIRE). Ogni invio nel registro.
- Non gestito: l'esito `ios.shortcut_run` (Jarvis legge HA solo via REST, non riceve gli eventi).
- Test: `tests/test_chiamate.py` (14). Da provare sull'iPhone vero.

## Blocco 7 · Collaudo: fatto (verde)
Report in `docs/collaudo.md`: 860 test, mutazione 91%, 6 misure headless, voce vera (primo audio 1,19 s), chat vera,
letture reali (6 server, HA), agent vero in HTTPS, durata 30 minuti (+10 MB). Trovato: il pulsante WoL era del NAS.

## Blocco 8 · Consegna: fatta
- Backup prima del passaggio: `/opt/backup/jarvis-v3-20261113-201041/` (config, state, deploy, unit installata,
  Caddyfile; senza `.env` e `.ssh/`).
- Passaggio a collaudo verde: unit v3 installata, servizio su 127.0.0.1:8000, dalla rete solo `https://192.168.1.230`
  (Caddy). Verificato: health v3 via HTTPS con la CA, 8000 chiusa dalla rete, `/ca` in http, agent senza token 401.
- Rollback provato davvero: `tools/rollback-v2.sh` → v2 in 2,6 s (worktree `/opt/jarvis-v2-rollback` sul tag
  `v3-partenza`), `tools/rollback-v2.sh --v3` → v3 in 2,5 s. Tag `v3` sulla consegna.

## Da fare a mano (Stefano), in ordine
1. **Kiosk e Mark LV ora vanno in HTTPS**: `http://…:8000` non risponde più dalla rete. Orange Pi: certificato con
   certutil e nuovo comando di avvio (guida su `http://192.168.1.230/ca`); Mark LV: `https://192.168.1.230` con la CA.
   Se serve tornare subito com'era: `sudo /opt/jarvis-v2/tools/rollback-v2.sh`.
2. `sudo /opt/jarvis-v2/tools/rigenera-chiavi.sh` (chiavi condivise in chat), poi nuova chiave in Mark LV e nei browser.
3. Certificato su iPhone, iPad, Mac, Windows (`/ca`); "Aggiungi alla schermata Home" sull'iPhone.
4. Rivedere `config/profilo.md` e `config/casa.yaml` (bozze; nomi scambiati in HA tra comodino e ingresso).
5. ~~MAC del PC~~ fatto il 13/11: `wol.pc_windows` → 10:7C:61:74:28:07 via HA. Prova del 13/11: pacchetto mandato e accettato da HA (`EXECUTED wol.pc_windows press`), ma il PC era già acceso, quindi l'accensione vera è ancora da provare: PC spento, cavo di rete, "Jarvis, accendi il PC" (o chiedilo a Claude), poi ping 192.168.1.4. Se non parte: WoL nel BIOS e nella scheda di rete, avvio rapido di Windows spento.
   Chiavi rigenerate da Stefano il 13/11.
6. Token Proxmox in sola lettura: `pveum user add jarvis@pve`, `pveum aclmod / -user jarvis@pve -role PVEAuditor`,
   `pveum user token add jarvis@pve hud --privsep 0`; in `.env`: `PROXMOX_TOKEN=jarvis@pve!hud=<segreto>`; riavvio.
7. Chiave root: `tools/prepara-chiave-root.sh`, riga in authorized_keys di pve, pve2 e linuxserver (ai container basta il nodo).
8. Agent su PC Windows e Mac (`docs/agent-pc.md`).
9. iPhone: `chiamate.notify` in config.yaml, contatti in `rubrica.yaml`, tre Comandi rapidi (`docs/comandi-rapidi.md`).
10. Prove con la voce vera: wake word, conferme, eco, chat che continua la voce, "mi metto al computer".
