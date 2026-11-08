# Protocollo tra backend e dashboard

Fonte: `/opt/jarvis/backend/static/index.html`, `server.py` e `cascade.py` del v1 (tag `v1`), letti il 3/11/2026.
L'HUD della fase 2 deve parlare questa lingua. Il v2 la implementa tutta.

## Accesso

- La chiave dashboard (`DASHBOARD_KEY`) arriva nella pagina con `?key=…`. Il v1 la salva in `localStorage`
  (`jk`) e, se manca, la chiede con `prompt()`.
- REST: intestazione `X-Jarvis-Key: <chiave>`. Mark LV usa `X-Client-Key: <CLIENT_KEY>`.
- WebSocket: `?key=<chiave>` nell'indirizzo. Se la chiave è sbagliata, il server chiude con codice 1008.
  Nei log la chiave diventa `key=***`.
- Altri parametri della pagina:
  - `?display=1`: schermo senza pulsanti (Orange Pi, fase 7);
  - `?camera=1`: il dispositivo fa da telecamera e si collega a `/camsrc`.

## REST

"dashboard" = `X-Jarvis-Key` (o `?key=` sui WebSocket) **oppure** il cookie di un dispositivo ricordato; sui
WebSocket il cookie vale solo con `Origin` uguale a `Host`. `/api/test/voice` vuole sempre la chiave.

| Metodo e percorso | Chiave | Corpo | Risposta |
|---|---|---|---|
| `GET /api/hud` (nuovo) | dashboard | | dati dei pannelli dell'HUD |
| `POST /api/root/close` (nuovo) | dashboard | `{"host"}` | chiude la sessione root |
| `GET /api/health` (nuovo nel v2) | nessuna | | `{"status":"ok","jarvis":"v2"}` |
| `POST /api/request` | dashboard | `{"entity","action"}` | esito (vedi sotto) |
| `POST /api/reject` | dashboard | `{"confirm_id"}` | esito |
| `POST /api/test/voice` | dashboard | `{"confirm_id"}` | solo con `JARVIS_TEST_MODE=1`, altrimenti 404; canale `voice` |
| `POST /api/devices/remember` (nuovo) | dashboard | `{"name"}` | imposta il cookie `jarvis_device` (httpOnly, SameSite=Strict, 90 giorni) |
| `GET /api/devices` (nuovo) | dashboard | | `[{"id","name","created","expires","current"}]` |
| `POST /api/devices/revoke` (nuovo) | dashboard | `{"id"}` | `{"status":"ok"}` o 404 |
| `POST /api/devices/pair-code` (nuovo) | dashboard | | `{"code","expires"}`: 6 cifre, 5 minuti, una volta, 5 tentativi |
| `GET /pair`, `POST /api/devices/pair` (nuovo) | nessuna | `{"code","name"}` | pagina del kiosk; con il codice giusto imposta il cookie, altrimenti 403 |
| `POST /api/camera` | dashboard | `{"on": bool}` | `{"status","state"}` o `{"status":"error","detail"}` |
| `GET /api/catalog` | client | | `[{"id","name","state","risk","actions"}]` |
| `POST /api/client/request` | client | `{"entity","action"}` | esito |
| `POST /api/client/confirm` | client | `{"confirm_id","channel":"voice","text":"<frase sentita>"}` | esito. Se `text` non contiene "confermo" o contiene un rifiuto: `not_confirmed`. Azione high o canale `visual`: 403 (le high si confermano solo con la voce di Jarvis). Altro canale: 400. Senza `text`: 422 (**cambiato rispetto al v1**) |
| `POST /api/client/reject` | client | `{"confirm_id"}` | esito |

Esito di un'azione: sempre `status`, quasi sempre anche `entity`/`action`.

| `status` | Campi in più | Significato |
|---|---|---|
| `ok` | `state` (per letture e ops), per il meteo `adesso`/`previsioni` | eseguita |
| `needs_confirmation` | `confirm_id`, `risk` | in attesa |
| `waiting` | `confirm_id`, `missing` (`["voice"]`), `got`, `needs` (2), `detail` | high: prima conferma a voce ricevuta, manca la seconda |
| `denied` | | non consentita dalle regole |
| `rejected` | `confirm_id` | rifiutata |
| `expired` | `confirm_id` | scaduta o inesistente |
| `not_confirmed` | `confirm_id`, `detail` | Mark LV: la frase non vale come conferma; l'attesa resta com'era |
| `error` | `detail` | errore (HA, SSH, parametri) |

## WebSocket `/ws`: eventi per la dashboard (server → browser)

Il browser non manda niente: il server ignora quello che riceve.

| `type` | Campi | Quando |
|---|---|---|
| `hello` | `test_mode`, `items` (attese) | appena collegato |
| `pending` | `items` | ogni volta che le attese cambiano (anche per scadenza, controllo ogni 2 s) |
| `frame` | `data`: JPEG in base64, oppure `null` (telecamera spenta) | fotogrammi della telecamera |
| `heard` | `ts`, `text` | frase trascritta dell'utente |
| `say` | `ts`, `text` | risposta di Jarvis |
| `tool` | `ts`, `text` (+ `by` per le richieste) | azione chiesta, tempi, servizio usato |
| `result` | `ts`, `text` (+ `source:"ops"` dal v2 per gli esiti in background) | esito o messaggio di sistema |
| `confirm` | `ts`, `text` | serve conferma / manca un canale |
| `denied` | `ts`, `text` | negata o rifiutata |
| `error` | `ts`, `text` | errore |
| `voice` | `engine`, `model`, `paused` ({modello: secondi}) | nuovo: motore in uso e pause di quota, a ogni connessione |
| `voice_state` | `awake` | nuovo: Jarvis si sveglia o torna a dormire |
| `root_sessions` | `items`: `[{"host","expires"}]` | nuovo: sessioni root aperte (banner rosso) |
| `terminal` | `ts`, `host`, `level`, `command`, `ok`, `output` | nuovo: comando eseguito, già senza segreti |

Etichette usate dal v1 nel registro: heard=tu, say=jarvis, tool=azione, result=sistema, confirm=conferma,
denied=negato, error=errore.

Elemento di `items`: `{"confirm_id","entity","action","risk","expires" (epoch s),"got" (una voce `"voice"` per ogni conferma),
"needs" (1 per medium, 2 per high),"detail"}`. `POST /api/confirm` non esiste più: si conferma solo a voce. In `detail` c'è il testo completo dello script proposto, con lo sha256.

## WebSocket `/audio`: voce

- Browser → server:
  - audio binario PCM 16 bit mono a **16 kHz** (AudioContext a 16000, AudioWorklet);
  - JSON `{"type":"wake"}` (pulsante "Parla ora") e `{"type":"sleep"}`;
  - JSON `{"type":"interrupt"}` (nuovo): ferma Jarvis mentre parla;
  - JSON `{"type":"playback_done"}` (nuovo): la coda di riproduzione del browser è vuota. Serve alla regola del
    "confermo": la fine dell'audio di Jarvis è la più tarda tra questo segnale e la stima del server.
- Server → browser:
  - audio binario PCM 16 bit mono a **24 kHz**, in pezzi da 24000 byte;
  - JSON:
    - `{"type":"state","awake":bool}`: al passaggio a `true` il browser fa un bip;
    - `{"type":"interrupted"}`: il browser ferma subito l'audio in riproduzione;
    - `{"type":"busy"}`: un altro dispositivo sta già usando la voce.

## WebSocket `/camsrc`: sorgente della telecamera

- Server → dispositivo: `{"type":"camera","on":bool}`.
- Dispositivo → server: fotogrammi JPEG binari (qualità 0.6). Quelli sopra 500 KB vengono scartati.
- La telecamera si spegne da sola dopo 120 s (30 s per una foto chiesta da Jarvis) e anche quando il
  dispositivo si scollega. Il v1 si ricollega da solo dopo 3 s.
