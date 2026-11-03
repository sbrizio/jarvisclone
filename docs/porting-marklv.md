# Porting di Mark LV nel v2: piano (fase 1, passo 1)

Scritto il 3/11/2026 leggendo il codice, in sola lettura. In questo passo non è stato scritto codice nel v2.

**Sorgente letto:** `https://github.com/FatihMakes/Mark-LV`, clonato in `/opt/mark-lv-src`.
- Commit **`4d4035c1b40a3bc796ac63f2f1b6a99bc0dd334d`** del 17/10/2026 ("Update .gitignore").
- Il readme chiama questa versione **Mark LVI (56)**: il repository si chiama ancora Mark-LV.
- Dimensioni: 76 file, circa 38.500 righe; `ui.py` da solo ne ha 7.192 e `main.py` 2.648.

**Licenza:** CC BY-NC 4.0, "Copyright (c) 2026 FatihMakes", uso commerciale non consentito. Ogni file portato o
adattato avrà in testa:

`Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c`

Il v2 avrà anche un file `NOTICE` con il credito e il link alla licenza.

Legenda: **[V]** = verificato sul codice o con un comando; **[I]** = ipotesi da provare.

---

## 1. Decisione per ogni file

**Portare** = quasi invariato. **Adattare** = si prende la logica e la si riscrive per il server, senza UI.
**Scartare** = non entra.

### Radice

| File | Cosa fa | Decisione | Motivo |
|---|---|---|---|
| `main.py` | Avvio + classe `JarvisLive` (sessione Live, audio, strumenti, riconnessione) + strumenti interni | **Adattare, solo `JarvisLive`** | Vedi il dettaglio qui sotto |
| `ui.py` | Interfaccia PyQt6 (7.192 righe) | Scartare | Niente PyQt6: l'interfaccia è il browser |
| `setup.py` | Installa le dipendenze e i browser Playwright | Scartare | Da noi `requirements.txt` con versioni fissate |
| `requirements.txt` | Dipendenze di Mark LV | Scartare (come da istruzioni) | Prendiamo solo i pacchetti necessari, con versione |
| `readme.md` | Documentazione e misure dell'autore | Solo riferimento | Fonte delle misure citate qui |
| `LICENSE` | CC BY-NC 4.0 | Riferimento | Da citare in `NOTICE` |
| `.gitignore` | | Scartare | |

**Da `main.py` si portano [V]:**
- `_build_config()`:
  - trascrizioni in entrata e in uscita;
  - `session_resumption` con il codice di ripresa (handle) salvato;
  - `context_window_compression` a finestra scorrevole;
  - voce;
  - `proactivity` e "tuning" come campi facoltativi, che si tolgono se il server li rifiuta.
- `_receive_audio()`:
  - salva il codice di ripresa solo quando `resumable` è vero;
  - pulisce e de-duplica le trascrizioni (`_clean_transcript`, `_is_repeat_chunk`);
  - gestisce `turn_complete`;
  - esegue gli strumenti richiesti (`tool_call`) e risponde con `send_tool_response`.
- `interrupt()`, `set_speaking()` e la "coda dell'eco" (`_tail_until`, `_TAIL_MARGIN = 0.25 s`).
- Il guardiano dei silenzi (`_watch_stall`): se il server tace per 30 s dopo un invio, ricostruisce la sessione mantenendo il contesto.
- `_ReconnectSignal`, per una riconnessione volontaria con o senza contesto.
- La scala degli errori in `run()`:
  - codice di ripresa rifiutato → si riparte pulito;
  - quota → modello successivo;
  - tuning rifiutato → si toglie;
  - audio proattivo rifiutato → si toglie;
  - chiave non valida → ci si ferma;
  - rete → si riprova con attesa crescente da 3 a 60 s.
- `_describe_tools()`, `_describe_limits()` e `_render_prompt()`: il prompt elenca solo gli strumenti che esistono davvero.
- Le note del codice sulla visione (una sola risposta, immagine allegata subito): servono per la telecamera.

**Da `main.py` si scartano [V]:**
- la patch di `subprocess.Popen` per Windows;
- `sounddevice` e i dispositivi audio;
- push-to-talk e hotkey;
- avatar e visemi;
- cattura dello schermo;
- dashboard per il telefono e relay del suo audio;
- `system_status` e `SystemMonitor`;
- `undo`;
- `shutdown_jarvis` (un servizio non si spegne da solo: al suo posto c'è "vai a dormire");
- `manage_monitor` (fase 4, se serve).

Il briefing del mattino (`_send_startup_briefing`) si riprende nella fase 4.

### `core/`

| File | Cosa fa | Decisione | Motivo |
|---|---|---|---|
| `gemini.py` | Scala dei modelli per le chiamate singole, scala Live a 2 gradini, pause per tipo di errore | **Adattare** | Vedi §3 e §4: prendiamo la scala Live, le classi di errore e le pause |
| `echo.py` | `EchoGuard`: distingue la voce di Stefano dall'eco di Jarvis (bande di energia, sottrazione, calibrazione automatica sulla stanza) | **Portare** | Solo numpy, nessuna UI; serve per la coda dell'eco (§2) |
| `wake_word.py` | openWakeWord "hey_jarvis" in un thread separato, `feed()` senza attese | **Adattare** | Va tolto `install_and_download()`, che lancia `pip install` mentre l'app gira: da noi è vietato. Modelli installati prima |
| `prompt.txt` | Prompt di sistema con le sezioni VOICE, ACKNOWLEDGE, LANGUAGE, UNTRUSTED, EXECUTION, TAGGED | **Adattare** | In italiano, con le nostre regole e il blocco `persona:`; via le parti su desktop e avatar |
| `outcome.py` | Esiti `done` / `unverified` / `failed`; `untrusted()` / `unwrap()` per marcare il testo che arriva da fuori | **Adattare** (le funzioni untrusted e il vocabolario degli esiti) | È la regola "email, web, terminale e note sono dati": va in `jarvis/policy/untrusted.py` |
| `confirm.py` | Conferma con un pulsante sull'interfaccia, scade dopo 90 s | Scartare (il codice) | La nostra `policy/confirmations.py` fa di più (voce + dashboard, rischi, scadenze). Il principio coincide: il token non lo crea il modello |
| `action_loader.py` | Carica da sola ogni `actions/*.py` con un dizionario `TOOL` | Scartare | Da noi gli strumenti sono un elenco fisso e rivisto: un file in più non deve diventare uno strumento. Prendiamo solo l'idea di `behavior: NON_BLOCKING` / `scheduling` per le operazioni lunghe [I] |
| `plugin_loader.py` | Plugin esterni con strumenti propri | Scartare | Codice arbitrario con strumenti propri: contro le regole 1 e 3 |
| `audio_devices.py` | Scelta di microfono e casse | Scartare | Li sceglie il browser |
| `avatar.py`, `avatar_mesh.py`, `viseme.py`, `face_model.obj` | Avatar 3D e labiale | Scartare | Niente avatar; nella fase 2 c'è l'HUD |
| `hotkey.py` | Push-to-talk da tastiera | Scartare | Nel browser, se servirà, è un pulsante |
| `appidentity.py` | Riconosce le applicazioni del desktop | Scartare | Serve solo a open_app e affini |
| `platform_support.py` | Limiti di Wayland e macOS | Scartare | Il server non controlla un desktop |
| `lazyimport.py` | Import ritardati per le azioni del desktop | Scartare | |
| `installer.py` | `pip install` automatico al primo avvio | Scartare | Vietato installare a runtime |
| `undo.py` | Annulla le modifiche fatte sul PC | Scartare | Nel v2 non ci sono azioni locali reversibili |
| `stt.py`, `tts.py`, `llm_client.py` | Motori della versione "MARK XL" | Scartare | **Codice morto [V]: nessun file li importa** |
| `__init__.py` | | Scartare | |

### `providers/` (il motore di riserva: trascrizione → LLM → voce)

| File | Cosa fa | Decisione | Motivo |
|---|---|---|---|
| `base.py` | Il contratto: 4 metodi (`send_realtime_input`, `send_client_content`, `send_tool_response`, `receive`) e gli eventi `Msg` | **Adattare** | Con lo stesso contratto per Live e riserva, la sessione vocale non deve sapere quale motore sta girando |
| `engine_pipeline.py` | La conversazione senza Live: fine turno dall'audio, frasi mandate alla voce man mano che arrivano, filtro del ragionamento, nessun blocco reciproco tra invio e ricezione | **Adattare** → `jarvis/voice/fallback.py` | È la regola 6 già pensata. Al posto dei suoi provider usiamo Groq STT (codice v1), `jarvis/llm.py` e Piper |
| `schema.py` | Converte le dichiarazioni degli strumenti dal formato Gemini a quello OpenAI e le accorcia | **Adattare in parte** | Serve per dare gli stessi strumenti a `llm.py` nella riserva |
| `audio.py` | Conversioni: ricampionamento, wav → pcm, pezzi da 50 ms | Adattare se serve | Il v1 aveva già `_to_out_rate`; sceglieremo il più semplice |
| `stt_whisper.py` | Whisper locale o API `/v1/audio/transcriptions` | Solo riferimento | Usiamo il codice Groq del v1 (`docs/recupero-v1.md`) |
| `tts_piper.py` | Piper multilingua | Solo riferimento | Usiamo il codice Piper del v1 e la voce `paola` |
| `llm_openai.py` | Client OpenAI-compatibile in streaming | Scartare per ora | Abbiamo `jarvis/llm.py`; lo streaming si valuta se la riserva è lenta [I] |
| `registry.py`, `__init__.py` | Scelta dei provider da interfaccia | Scartare | Da noi la configurazione è fissa in `config.yaml` |
| `tts_elevenlabs.py`, `tts_system.py` | Altre voci | Scartare | A pagamento, oppure voci di sistema |
| `_tests.py` | Test del motore di riserva | Solo riferimento | Idee per i nostri test |

### `memory/`, `config/`, `dashboard/`, `plugins/`

| File | Cosa fa | Decisione | Motivo |
|---|---|---|---|
| `memory/memory_manager.py` | Memoria a categorie in JSON; nel prompt va solo il nucleo (900 caratteri) più l'indice delle chiavi; `search_memory()` per `recall_memory`; riassunto di fine sessione | **Adattare** → `jarvis/brain/memory.py` | File in `state/memory.json`, filtro dei segreti prima di salvare, valori trattati come dati |
| `memory/config_manager.py` | Impostazioni in `api_keys.json` (voci, tuning, wake word…) | Scartare | Da noi `config.yaml`. Si annota: voci disponibili `Charon, Puck, Kore, Fenrir, Aoede`, predefinita **Charon** [V]; tuning dei turni spento di default |
| `config/__init__.py`, `config/jarvis.ico` | Rileva il sistema operativo, icona | Scartare | |
| `dashboard/server.py` | Dashboard per il telefono (FastAPI, cifratura AES, certificati autofirmati, `/ws/phone-audio`) | Scartare | Abbiamo `jarvis/web/`. È lo stesso schema che useremo: microfono del browser via WebSocket |
| `dashboard/static/app.html` | Pagina per il telefono | Scartare | Si prende solo il modo di aprire il microfono (§2) |
| `dashboard/static/login.html`, `crypto-js.min.js` | | Scartare | |
| `plugins/_template.py`, `plugins/__init__.py` | Modello per un plugin | Scartare | Niente plugin |

### `actions/`

| File | Cosa fa | Decisione | Motivo |
|---|---|---|---|
| `web_search.py` | Ricerca: grounding Gemini via REST (con pausa di 15 min dopo un 429), riserva DuckDuckGo (`ddgs`), risultato marcato `untrusted("web")` | **Adattare** | Strumento esplicito invece del `google_search` integrato in Live: così il risultato passa da noi e viene marcato come dato |
| `weather_report.py` | **Apre una ricerca Google nel browser [V]** | Scartare | Non dà dati. Il meteo arriva da HA (`weather.forecast_casa`, previsioni a 4 giorni già nel v2) |
| `proactive.py` | Decide quando parlare senza essere chiamato (15 min di silenzio, 20 min tra due interventi, ora del giorno) | **Adattare, nella fase 4** | Insieme ai briefing; solo la logica, senza strumenti |
| `reminder.py` | Promemoria con lo scheduler del sistema operativo (`schtasks`, `systemd-run`, `at`) e uno script che si cancella da solo | **Adattare l'idea, fase 4** | Niente processi né scheduler di sistema: promemoria in `state/`, timer nel server, annuncio a voce e nell'HUD |
| `background_monitor.py` | Argomenti seguiti ogni giorno con le notizie DDG | Rimandare (fase 4, facoltativo) | |
| `system_monitor.py` | CPU/RAM del PC | Scartare | Lo stato del lab arriva dall'agente e da HA |
| `code_helper.py`, `dev_agent.py`, `computer_control.py`, `computer_settings.py`, `open_app.py`, `desktop.py`, `browser_control.py`, `file_controller.py` | Eseguono codice o comandi, controllano la macchina | **Scartare** | Regola 1: il modello non ha mai una shell |
| `screen_processor.py`, `file_processor.py` | Cattura dello schermo, lettura di file locali | Scartare | Per la vista c'è già la nostra telecamera (`jarvis/camera.py`) |
| `send_message.py`, `video_player.py`, `game_updater.py`, `youtube_video.py`, `flight_finder.py` | Messaggi, video, giochi, YouTube, voli (con subprocess o browser) | Scartare | Fuori dal progetto e quasi tutti eseguono processi |

---

## 2. Come scorre l'audio

```
 BROWSER (PC oggi, Orange Pi domani)                    SERVER v2 (VM jarvis)
 getUserMedia(echoCancellation, noiseSuppression,
              autoGainControl, channelCount 1)
 AudioContext 16 kHz + AudioWorklet
   └─ PCM 16 bit mono 16 kHz ── binario su /audio ──► VoiceSession
                                                       ├─ addormentato: solo wake word (openWakeWord, locale)
                                                       ├─ sveglio: → Live (send_realtime_input)
                                                       │           oppure → riserva (VAD → Groq → llm → Piper)
                                                       └─ mentre parla: microfono NON inoltrato
 AudioContext 24 kHz, coda di riproduzione ◄── PCM 16 bit mono 24 kHz, binario ──┘
   └─ {"type":"playback_done"} quando la coda si svuota ──► chiude la "coda dell'eco"
```

**Formati [V].** Entrano 16 kHz e escono 24 kHz, 16 bit mono: sono i formati di Gemini Live (`SEND_SAMPLE_RATE` e
`RECEIVE_SAMPLE_RATE` in `main.py`). Il v1 usava gli stessi, quindi il browser oggi non va cambiato per l'audio.
Mark LV divide l'audio in uscita in pezzi da 2.400 byte (50 ms) proprio perché l'interruzione sia rapida.

**Wake word: sul server [V].** Come nel v1 e come in Mark LV:
- mentre Jarvis dorme, l'audio va solo al rilevatore locale e **non arriva mai a Google**;
- ci si sveglia con "Hey Jarvis" o con il pulsante dell'HUD (`{"type":"wake"}`);
- dopo 120 s senza che Stefano parli si torna a dormire (`WAKE_SLEEP_TIMEOUT` di Mark LV).

Conseguenza: il browser manda sempre audio al server, circa 256 kbit/s. In LAN non è un problema; da fuori via
Tailscale (fase 5) si valuterà se spostare la wake word nel browser [I].

**Eco: due livelli.**
1. **Browser:** `echoCancellation: true`, come fa il dashboard per il telefono di Mark LV [V]. Che la
   cancellazione d'eco di Chrome copra l'audio riprodotto dalla stessa pagina con WebAudio, e funzioni con la cassa
   Bluetooth dell'Orange Pi (che ha latenza alta), è un'ipotesi da provare sull'hardware vero [I].
2. **Server:** `EchoGuard` di `echo.py` solo nella "coda" dopo che Jarvis ha finito di parlare:
   - lascia passare una voce diversa e scarta l'eco della propria;
   - il server ha come riferimento esatto l'audio che ha mandato;
   - il punto debole è l'allineamento nel tempo: tra invio e riproduzione c'è la latenza di rete e del buffer. Mark
     LV tiene 1,5 s di storia, e con `playback_done` dal browser stimiamo quando la coda finisce davvero [I].

**Mentre Jarvis parla il microfono non viene inoltrato** [V, come Mark LV]. È anche la prima difesa per la regola 4:
se l'eco di Jarvis arrivasse a Gemini, comparirebbe in `input_transcription` come se l'avesse detto Stefano (vedi §5).

**Interrompere Jarvis.**
- **Pulsante dell'HUD o "dormi"** (`{"type":"interrupt"}` / `{"type":"sleep"}`):
  1. il server svuota la coda audio;
  2. scarta il resto del turno fino al prossimo `turn_complete` (flag `_interrupted`, come Mark LV);
  3. manda `{"type":"interrupted"}`, e il browser ferma subito la riproduzione (lo fa già il v1).
- **`server_content.interrupted` da Live**, quando il server sente parlare: si gestisce allo stesso modo.
- **Interrompere a voce** mentre Jarvis parla: Mark LV lo tiene **spento** [V]. Il codice per farlo c'è in
  `echo.py`, ma l'autore scrive che "dipende dalla stanza". Da noi parte come opzione `voice.barge_in: false`, da
  provare dopo aver verificato la cancellazione d'eco del browser [I].

---

## 3. Quota di Gemini Live

**Cosa fa Mark LV [V]** (`core/gemini.py`, fine di `main.py`):
- **Scala Live a due gradini:** `gemini-3.1-flash-live-preview`, poi `gemini-2.5-flash-native-audio-preview-12-2025`.
  Scelta voluta: i modelli Live "non si sostituiscono l'uno all'altro" perché accettano campi diversi, e la stessa
  chiave vede modelli Live che non sono assistenti (trascrizione, traduzione, robotica).
- **Quando cambia gradino:** solo per quota o modello non disponibile, mai per un errore di rete o una chiave
  sbagliata, che porterebbero tutta la scala "contro lo stesso muro".
- **Pause:**
  - quota (429): **5 minuti**;
  - modello inesistente o vietato (404/403/"not supported"): **6 ore**;
  - occupato o scaduto (503/504): **30 minuti**, ma solo nella scala delle chiamate singole.
- **Tutti in pausa:** usa comunque il primo gradino e riprova ogni 15 s, perché "rifiutarsi di collegarsi non è mai la
  risposta migliore".
- **Due "pool" di quota separati:**
  - le parole dell'autore: "Gemini's Live quota and its text quota are separate pools, and on the free tier it is
    the TEXT pool that runs out first";
  - per questo Mark LV fa anche le chiamate di servizio (riassunti, JSON) con sessioni Live usa e getta, fino a 3 in
    contemporanea, per non consumare la quota testo;
  - la ricerca con grounding resta su REST, perché Live non restituisce le fonti.
- **Nostra prova d'ascolto 2:** i modelli **TTS** hanno una terza quota, giornaliera, finita dopo circa 12 richieste
  [V]. Da tenere a mente per la voce Piper/Gemini della riserva.

**Modelli Live visibili sulla chiave di Stefano [V]** (elenco dei modelli, 3/11/2026):
- `gemini-3.8-live`, `gemini-3.8-live-extended-thinking`;
- `gemini-3.1-flash-live-preview`;
- `gemini-2.5-flash-native-audio-latest`, `-preview-09-2025`, `-preview-12-2025`;
- da escludere perché non sono assistenti: `gemini-3.5-transcribe-live`, `gemini-3.5-live-translate-preview`,
  `gemini-robotics-er-2-streaming-preview`.

**Proposta di scala per il v2:** tre gradini al massimo. L'ordine si misura nel passo 2 (tempo al primo audio,
italiano, chiamate agli strumenti, voce Charon disponibile). Candidati: `gemini-3.8-live` (usato dal v1),
`gemini-3.1-flash-live-preview` e `gemini-2.5-flash-native-audio-preview-12-2025` (i due di Mark LV) [I].

**Come misureremo la quota sulla chiave di Stefano:**
1. **Registro delle sessioni** in `state/voice_usage.jsonl`: per ogni sessione si scrivono modello, inizio e fine,
   secondi di audio in entrata e in uscita, turni, e i token di `usage_metadata` se Live li manda [I]. Mai la chiave,
   mai il testo.
2. **Ogni 429:** ora, modello e tipo di limite letto dal messaggio d'errore (`PerMinute` o `PerDay`, nome della
   quota, `retryDelay`), con lo stesso filtro che toglie la chiave usato in `prova_voci.py`.
3. **`/api/voice/status`** e un pannello nell'HUD: motore attivo, modello, pause in corso, minuti di conversazione
   di oggi.
4. **Una settimana di uso normale:** si leggono il primo 429 di ogni giorno e i minuti fatti fino a lì. Stefano
   confronta con la pagina dei limiti di Google AI Studio.

**Quando Live finisce (regola 6):** si passa alla riserva solo quando **tutti** i gradini Live sono in pausa per quota.
- Lo si dice una volta sola: "Il cervello principale è a riposo, uso quello di riserva".
- Allo scadere della pausa si riprova Live, e lo si riattiva solo in un momento di silenzio, mai a metà di un turno [I].
- Se anche `llm.py` risponde "nessun servizio", si passa alla modalità di emergenza.

---

## 4. Come si unisce `core/gemini.py` al nostro `jarvis/llm.py`

**Proposta: due scale separate, con le stesse regole per le pause.**

- **Scala Live** (`jarvis/voice/live_models.py`):
  - corta, per la conversazione;
  - prende da Mark LV `live_model()` e `note_live_failure()`: si cambia gradino solo per quota o modello non disponibile.
- **Scala testo** = l'attuale **`jarvis/llm.py`** (Gemini via endpoint OpenAI-compatibile, Groq, OpenRouter):
  - è il cervello della riserva e delle chiamate di servizio;
  - si aggiungono da Mark LV la classe "occupato o scaduto" (503/504 → 30 min invece dei 5 di oggi) e un timeout per
    chiamata già esplicito.
  - Le pause per 429 (10 min) e per 401/403/404 (6 h) restano le nostre.

**Perché non una scala unica:**
- un modello Live e un modello testo non sono intercambiabili: uno parla in audio con lo stato della sessione,
  l'altro risponde in testo senza stato;
- Groq e OpenRouter non hanno un'API Live;
- metterli in una sola fila mescolerebbe due cose diverse, che è proprio l'errore che Mark LV evita.

**Non portiamo per ora** il trucco di Mark LV "Live usato come primo gradino per le chiamate singole": è complesso, e da
noi le chiamate di servizio sono poche (riassunto della memoria). Se nella misura del §3 si vedrà che la quota testo
di Gemini finisce presto, Groq e OpenRouter coprono già la riserva [I].

---

## 5. Strumenti per il modello Live

Ogni strumento passa da `actions.request_action()`, da `ops.*` o da `confirmations`. Nessuno chiama HA o SSH
direttamente (regola 3). I risultati che contengono testo arrivato da fuori (log, output di diagnosi, web, note)
vengono:
1. passati dal **filtro dei segreti**;
2. **marcati come dati** con `untrusted()`.

Solo dopo vanno al modello, perché sul piano gratuito Google può usarli per l'addestramento.

| Strumento | Cosa fa | Passa da | Rischio |
|---|---|---|---|
| `leggi_stato(entity_id)` | Stato di un'entità HA; per `weather.*` anche le previsioni a 4 giorni (meteo e NAS via HA) | `actions.request_action(…, "read")` | low (solo entità elencate) |
| `esegui_azione(entity_id, azione)` | Accende, spegne, preme… un'entità HA | `actions.request_action` | quello di `entities.yaml`: low / medium / high; non elencato = negato |
| `server_operazione(host, operazione, argomento, dettaglio)` | Agente sui server: status, diag, apt-check, list-scripts | `ops.server_op` | low |
| idem: `unschedule-script` | | `ops.server_op` | medium |
| idem: `service-restart`, `apt-upgrade`, `apt-full-upgrade`, `run-script` | | `ops.server_op` | high |
| `proponi_script(host, nome, descrizione, contenuto)` | Propone uno script; si vede e si approva dalla dashboard | `ops.propose_script` | high (scade dopo 300 s) |
| `pianifica_script(host, nome, ora, minuto)` | Pianifica uno script già installato | `ops.schedule_script` | high |
| `conferma_vocale(codice)` | **Non** conferma da sé: controlla la **trascrizione della voce di Stefano** | `voice/confirm.py` → `confirmations.confirm(cid, "voice")` | aggiunge solo il canale voce; high richiede ancora la dashboard |
| `annulla_azione(codice)` | Rifiuta un'attesa | `confirmations.reject` | low (togliere un'azione è sempre sicuro) |
| `ricorda(categoria, chiave, valore)` | Salva un fatto (ex `save_memory`) | `brain/memory.py` con filtro dei segreti | low |
| `cerca_memoria(query)` | Cerca nella memoria (ex `recall_memory`) | `brain/memory.py` | low |
| `cerca_web(query, modo)` | Ricerca web (ex `web_search`): grounding Gemini REST, riserva DDG | `brain/web_search.py`, risultato `untrusted("web")` | low (sola lettura; il testo è un dato) |
| `telecamera(azione, domanda)` | Accendi, spegni, guarda | `camera.py` (si spegne da sola dopo 120 s) | low, come nel v1 |
| `dormi()` | Torna ad aspettare "Hey Jarvis" (al posto di `shutdown_jarvis`) | `VoiceSession.sleep()` | low |

**Cose da sapere:**
- **Host non elencati:** "connettiti a nodo1" porta a `server_operazione`. Un host che non è in `hosts.yaml` risponde
  con "host sconosciuto" e l'elenco degli host [V, `ops.py`]. Il prompt dirà di chiedere a Stefano, mai di indovinare.
- **Regola 4, come la implementiamo:**
  - `voice/confirm.py` tiene le frasi di `input_transcription` con l'ora d'arrivo, come la `voice_confirm` del v1;
  - accetta solo quelle arrivate **dopo** la creazione dell'attesa (`confirmations.get(cid)["created"]`) e usa
    `policy/phrases.is_confirmation` ("confermo" senza rifiuti, "non" compreso);
  - `output_transcription`, cioè quello che dice Jarvis, non entra mai.
- **Tre rischi aperti sulla regola 4:**
  1. **L'eco di Jarvis.** Se arrivasse a Gemini, diventerebbe `input_transcription`. Difese: microfono chiuso mentre
     Jarvis parla, `EchoGuard` sulla coda dell'eco, e il prompt che vieta a Jarvis di dire "confermo" (lo faceva
     già il v1). Le frasi di prova "di' confermo" vanno riformulate, per esempio "Rispondi con la parola di conferma" [I].
  2. **I tempi.** La trascrizione può arrivare **dopo** che il modello ha già chiamato `conferma_vocale`.
     Proposta: attendere al massimo 1,5 s le frasi in arrivo prima di rispondere `not_confirmed` [I].
  3. **Più voci nella stanza.** La trascrizione non riconosce chi parla: "confermo" detto da un'altra persona vale
     come quello di Stefano (come nel v1). Per le azioni high resta comunque obbligatoria la dashboard.
- **NAS:** oggi in `entities.yaml` ci sono solo `sensor.nas_cpu_load`, `sensor.nas_temperatura` e i pulsanti
  `nas_reboot` / `nas_shutdown` (high). Per "i dischi del NAS" servono i sensori dei dischi, da aggiungere dopo la
  pulizia delle entità di HA (manutenzione, prima della fase 4).

---

## 6. Struttura proposta nel v2

```
jarvis/
  voice/
    __init__.py
    session.py       VoiceSession: una per il browser collegato a /audio (un solo microfono, gli altri "busy");
                     stati dormo / ascolto / penso / parlo; code audio; scelta del motore; interruzione;
                     coda dell'eco; addormentamento dopo 120 s         (da JarvisLive.run/_listen/_receive/_play)
    engine.py        contratto comune dei motori: 4 metodi + eventi     (da providers/base.py)
    live.py          motore Gemini Live: config, ripresa della sessione, compressione, campi facoltativi da
                     togliere, guardiano dei silenzi, riconnessione      (da main.py)
    live_models.py   scala Live e pause                                  (da core/gemini.py)
    fallback.py      motore di riserva: VAD → Groq STT → jarvis.llm → Piper, frase per frase
                                                                         (da providers/engine_pipeline.py + v1)
    emergency.py     modalità di emergenza: comandi semplici riconosciuti dal codice
                     (luci, prese, stato delle VM), voce Piper           (nuovo)
    wake.py          openWakeWord "hey_jarvis" in un thread               (da core/wake_word.py)
    echo.py          EchoGuard                                           (da core/echo.py)
    transcript.py    pulizia e de-duplica delle trascrizioni, registro delle frasi di Stefano con l'ora
    confirm.py       conferma_vocale dalla sola input_transcription (regola 4)
    tools.py         dichiarazioni degli strumenti del §5 + smistamento verso hub / ops / memoria
    prompt.py        costruisce il prompt: persona, regole, strumenti, limiti, memoria, ora
    prompt.txt       testo del prompt in italiano                         (da core/prompt.txt + v1)
  brain/
    __init__.py
    memory.py        memoria a lungo termine in state/memory.json        (da memory/memory_manager.py)
    web_search.py    ricerca con risultato marcato come dato             (da actions/web_search.py)
  policy/
    untrusted.py     untrusted() / unwrap() e vocabolario degli esiti    (da core/outcome.py)
    redact.py        filtro dei segreti (password, token, chiavi) per log, diagnosi, note; servirà anche
                     all'operazione terminal della fase 3
  web/
    routes_voice.py  WebSocket /audio
NOTICE               credito a Mark LV di FatihMakes, CC BY-NC 4.0, commit 4d4035c
```

**Configurazione:** in `config.yaml` arriva una sezione `voice:`. Contiene i modelli Live in ordine, la voce `Charon`,
la soglia della wake word, i 120 s prima di dormire e `barge_in: false`. Per la riserva: modello Groq e percorso della
voce Piper. In più il blocco `persona:`.

**Messaggi WebSocket nuovi**, da aggiungere a `docs/protocollo-ws.md`. I messaggi del v1 restano.

| Dove | Direzione | Messaggio | A cosa serve |
|---|---|---|---|
| `/audio` | browser → server | `{"type":"hello","sample_rate":16000,"echo_cancellation":true}` | il browser dice cosa ha ottenuto davvero da `getUserMedia` |
| `/audio` | browser → server | `{"type":"interrupt"}` | pulsante "zitto" dell'HUD |
| `/audio` | browser → server | `{"type":"playback_done"}` | la coda di riproduzione è vuota: chiude la coda dell'eco |
| `/audio` | server → browser | `{"type":"state","awake":bool,"phase":"sleeping\|listening\|thinking\|speaking"}` | estende `state` del v1 (`awake` resta) per il nucleo dell'HUD |
| `/audio` | server → browser | `{"type":"level","in":0..1,"out":0..1}` (al massimo 20 al secondo) | l'anello che reagisce alla voce (fase 2) |
| `/ws` | server → dashboard | `{"type":"voice","engine":"live\|riserva\|emergenza","model":"…","paused":{modello: secondi}}` | stato del motore e delle pause di quota |
| `/ws` | server → dashboard | `heard` / `say` come oggi | trascrizioni di Stefano e di Jarvis (dopo la pulizia di `transcript.py`) |

`wake`, `sleep`, `interrupted` e `busy` restano come nel v1.

---

## 7. Dipendenze nuove

Versioni del venv del v1, dove questi pacchetti sono già installati e funzionano. Dimensioni misurate su disco in
quel venv [V].

| Pacchetto | Versione | Serve a | Peso |
|---|---|---|---|
| `google-genai` | 2.34.0 | Gemini Live | ~20 MB. **Richiede `httpx` < 1** [V]: nel venv del servizio torna `httpx` 0.28.1 accanto a `httpx2` (Starlette continua a usare `httpx2`) |
| `numpy` | 2.4.6 | `EchoGuard`, wake word, conversioni audio | ~73 MB |
| `openwakeword` | 0.6.0 | wake word "hey_jarvis" | 9 MB + modelli di pochi MB (`hey_jarvis_v0.1.onnx`, `embedding_model`, `melspectrogram`; c'è anche `silero_vad.onnx`, utile alla riserva). Si porta dietro **onnxruntime** (68 MB), **tflite-runtime** (7 MB), **scipy** (~143 MB), **scikit-learn** (~51 MB), tqdm |
| `piper-tts` | 1.8.0 | voce della riserva e dell'emergenza | ~46 MB (onnxruntime in comune) + voce `it_IT-paola-medium` 61 MB, copiata dal v1 |
| `ddgs` | 9.16.1 (ultima su PyPI oggi [V]) | riserva della ricerca web | piccolo; si porta dietro `primp` e `lxml` (peso da misurare) [I] |
| `faster-whisper` *(facoltativo)* | 1.2.1 | trascrizione locale se anche Groq è esaurito (per l'emergenza) | pesante: ctranslate2 ~145 MB, av ~104 MB, tokenizers 12 MB + modello `small` 464 MB (già in `/opt/jarvis/models/whisper`). **Da decidere**: senza, la modalità di emergenza dipende da Groq |

**Totale stimato:** circa 450 MB senza faster-whisper, circa 1,2 GB con. Sul disco ci sono 88 GB liberi.

**Già nel venv del v2:** `websockets` 17.4, compatibile con `google-genai` (< 18), `requests`, `pydantic`.

**Non servono:** PyQt6, sounddevice, playwright, pyautogui, opencv, nessuno dei pacchetti per il desktop di Mark LV.

---

## Domande per Stefano

1. **Trascrizione locale per l'emergenza:** si installa faster-whisper (~700 MB), sì o no?
2. **Ricerca web:** strumento esplicito marcato come dato (proposto), oppure il `google_search` integrato in Live,
   più veloce ma senza la marcatura?
3. **Le frasi con "confermo":** Jarvis non deve pronunciare la parola. Ti va bene "rispondi con la parola di conferma"?
4. **Passo 2:** misurare i tre modelli Live candidati con Charon, prima di scrivere `live.py`?
