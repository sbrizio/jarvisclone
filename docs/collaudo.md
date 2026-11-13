# Collaudo v3 (blocco 7 di /opt/jarvis/docs/prompt di ripartenza.md)

Svolto il 13 novembre 2026 sulla VM `jarvis`. Istanza candidata `jarvis-collaudo` su 127.0.0.1:8001 con l'ambiente
vero (letto da systemd, mai stampato) e una chiave di collaudo nuova. Letture reali soltanto: nessuna azione su Home
Assistant, Proxmox, NAS o server.

| # | Prova | Esito | Dettagli |
|---|-------|-------|----------|
| 1 | pytest | PASS | 860 test, nessuna rete reale |
| 2 | Mutazione sui moduli di sicurezza (16 moduli) | PASS | 419 su 458 (91%): prima tornata 88%, poi test per i sopravvissuti di shell, pcs, calls, routes_pc (seconda tornata su quei 4: 226 su 241, 93%); `collaudo/mutazione*.txt`. Restano soprattutto testi dei messaggi e i valori di confirm.py già noti nel v2; da coprire: `shell.py:152` (uscita non JSON dell'agente QEMU) |
| 3 | Browser headless a 6 misure (1920×1080, 1280×720, Orange Pi 1024×600, tablet nei due versi, telefono) | PASS | console pulita, pannelli pieni, nessuno scorrimento orizzontale, niente scorrimento su schermi larghi; `collaudo/hud-*.png` |
| 3 | Schede Chat, Casa, Macchine, Memoria su iPhone, tablet, Orange Pi | PASS | nessun errore; `collaudo/v3-*.png` |
| 4 | Voce end-to-end: Chromium con microfono finto + Gemini Live vero | PASS | wake word OK, 76 kB di audio, Live a freddo 1,10 s, primo audio 1,19 s |
| 5 | Chat con il router vero (gemini-3.5-lite) | PASS | 3 domande su 3, 1,3-2,7 s; meteo letto con lo strumento; blocco di codice formattato |
| 6 | Letture reali | PASS | 6 server su 6 rispondono all'agente (status), HA collegato, 19 entità della mappa trovate in HA |
| 7 | Agent dei computer, programma vero in HTTPS (`tools/prova_agent.py`) | PASS | CA sbagliata rifiutata, abbinamento, comandi in 0,01 s, revoca che ferma l'agent, registro |
| 8 | Durata 30 minuti con HUD, microfono e schede che girano | PASS | RAM 279 → 289 MB, nessun errore; `collaudo/durata.txt` |
| 9 | Sicurezza: eco, injection, quota finita, root non consentito, chat che prova a confermare, VM senza accesso root, opnsense per nome e VMID | PASS | con finti (`tests/test_scenari.py`, `test_cervello.py`, `test_macchine.py`, `test_shell.py`) |

## Trovato dal collaudo reale
- `button.wake_on_lan_2c_56_dc_4b_1b_2f` in HA è **"Wake on LAN NAS"**: la bozza della postazione scrivania avrebbe
  acceso il NAS. Tolto dalla postazione e dal prompt; il PC non ha ancora un pulsante WoL.
- `media_player.smart_monitor_m5` è unavailable: la postazione usa `_m5_2`. In HA `light.luce_comodino` e
  `light.luce_ingresso` hanno i nomi scambiati; `light.scrivania` si chiama "Lampada tavolino".
- pve2 al 94% di CPU durante il collaudo.

## Limiti
- Wake word e conferme provate solo con voce sintetica: va provato con la voce vera.
- Injection, 429 e opnsense solo con finti, mai contro il modello reale; nessuna azione reale provata dalla chat.
- Sessioni root, Proxmox API, agent su Windows/Mac veri, Comandi rapidi: non provati, mancano chiave root, token,
  installazioni e iPhone (cose di Stefano).
- La chat sul modello lite risponde in modo sbrigativo ("la scena del salotto e la postazione": ha saltato buonanotte).


---

# Collaudo v2 (blocco E di /opt/jarvis/docs/finale-v2.md)

Svolto il 6-7 novembre 2026 sulla VM `jarvis`, porta 8001, con una `DASHBOARD_KEY` di prova. Nessuna modifica reale a
Home Assistant, Proxmox, NAS o server: i test usano finti, le uniche letture reali sono `status`.

| # | Prova | Esito | Dettagli |
|---|-------|-------|----------|
| 1 | pytest | PASS | 638 test, nessuna rete reale |
| 1 | Mutazione sui moduli di sicurezza | PASS | 167 su 177 (94%); `collaudo/mutazione.txt` |
| 2 | End-to-end, Chromium headless con microfono finto | PASS | wake word, 105120 byte di audio, nessun errore |
| 3 | Gemini reale | PASS | 8 sessioni su 10 |
| 4 | HUD a 1920×1080, 1280×720, mobile | PASS | console pulita, ogni pannello con dati; `collaudo/hud-*.png` |
| 5 | "confermo" dall'eco | PASS | con finti, `tests/test_scenari.py` |
| 5 | Injection in log e pagine web | PASS | con finti: arriva marcata come dato, niente parte |
| 5 | 429 → riserva → emergenza | PASS | con finti |
| 5 | Riavvio con attesa aperta | PASS | riavvio reale: attese 1 → 0, sessioni root vuote |
| 5 | opnsense, root non consentito | PASS | con finti |
| 6 | Durata 30 minuti | PASS | RAM 498 → 514 MB, nessun errore; `collaudo/durata.txt` |

## Tempi (ultima prova, codice finale)

| Fase | Tempo | Obiettivo |
|------|-------|-----------|
| Fine frase → primo audio (`primo_audio`) | 1,18 s (prove precedenti 1,08-1,26 s) | ≤ 2 s |
| Sessione Live a freddo | 1,00 s (0,76-1,22 s) | |
| Sessione Live a caldo | 0,82 s | |
| Sveglia → primo audio | 3,1 s (comprende la frase detta) | |

## Limiti di queste prove

- **Wake word**: solo voce sintetica con grafia fonetica ("Ei, Giarvis!"): Piper con "Hey Jarvis" non attiva il modello
  (punteggio 0,04). Il controllo automatico del volume del browser abbassa il punteggio. Va provata con la voce vera.
- **End-to-end**: nell'ultima prova il modello ha sentito il saluto e ha risposto "Eccomi", non l'ora: è provato il
  percorso audio, non la domanda completa. In una prova precedente ha chiamato `dormi` sentendo solo "Jarvis".
- **Durata**: microfono addormentato, nessuna sessione vocale. Non misura la memoria durante l'uso.
- **Sicurezza**: injection, 429 e opnsense con finti, mai contro il modello reale.
- **Sessione root**: mai aperta con una chiave reale, perché la crea Stefano.
- **Comandi distruttivi**: riconosciuti da una lista; uno non elencato parte senza conferma in sessione root.
- **opnsense**: `never_stop_vmids` è vuota perché la VMID non si è trovata, quindi `qm stop <id>` non è negato per numero.

## Mutazione: i 10 sopravvissuti

Il giro completo ne aveva lasciati 13. Tre scoprivano veri buchi nei test (non nel codice) e sono coperti da test nuovi:
"no" detto dopo "confermo", eco nel turno successivo, una sola riga di registro per turno. Gli altri non toccano i permessi:

- `voice/confirm.py` 55, 57, 66, 80, 82: il flag "definitivo", cambia solo se si attende la trascrizione tardiva.
- `voice/confirm.py` 42: l'orologio di default.
- `shell.py` 128, 131: testo di un messaggio.
- `shell.py` 224 (due): autore passato all'avviso per la voce, non al registro.

## Ripetizione dell'8 novembre 2026 (conferme solo a voce, dispositivi, approfondisci)

Istanza di prova su :8001 con la chiave di prova; produzione riavviata su :8000 con lo stesso codice.

| Prova | Esito | Dettagli |
|-------|-------|----------|
| pytest | PASS | 687 test, nessuna rete reale |
| Mutazione, passata completa | 168 su 183 (91%) | `collaudo/mutazione.txt`; poi bersagli aggiunti (`devices.py`, `deep.py`, test dei dispositivi per `auth.py`) |
| Mutazione dopo i test nuovi | 115 su 120 (95%) | auth, devices, deep, shell. Restano shell.py:128/131/224 (come il 6-7) e due innocue in devices.py (`mkdir`, `ensure_ascii`) |
| HUD alle tre misure | PASS | console pulita, pannello Dispositivi visibile |
| Voce end-to-end (E.2) | PASS | wake word, 122400 byte, sveglia → primo audio 3,0 s, `primo_audio` 1,28 s |
| Live a caldo (E.3) | PASS | fredda 0,84 s, calda 0,93 s |
| Abbinamento kiosk reale | PASS | codice sbagliato 403, cookie HttpOnly 90 giorni SameSite=Strict, riuso del codice 403, revoca → 401 |
| approfondisci con la chiave vera | PASS | `deep-mistral-large` (mistral-large-4), 16 s |

Non ripetuta: la durata di 30 minuti (E.6). Le conferme vocali doppie sono provate solo con i finti.
