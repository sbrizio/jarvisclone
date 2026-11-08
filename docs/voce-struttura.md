# Jarvis v2: struttura di `jarvis/voice/` (fase 1)

Proposta approvata da Stefano il 3/11/2026, con le sue decisioni. Riferimenti: `docs/porting-marklv.md` (piano di
porting di Mark LV), `prova-voci/indice-live.md` (prova dei modelli Live).

## Scelte già fatte

- **Modelli Live:** `gemini-3.8-live` come principale, `gemini-3.1-flash-live-preview` come riserva.
- **Voce:** Charon.
- **Trascrizione** della voce di Stefano **sempre in `it-IT` con il vocabolario** (`AudioTranscriptionConfig`):
  senza, "Confermo." veniva trascritto "Confirmo.".
- **Interrompere Jarvis a voce:** `barge_in: false` per ora. Si interrompe dal pulsante o con "dormi".
- **Due o più azioni in attesa:** la voce **non conferma niente**. Jarvis propone di annullarne una a voce ("Quale
  annullo?"); quando ne resta una sola si conferma come sempre.
- **Emergenza:** solo letture e azioni low; ciò che chiede conferma non si tocca (serve la voce completa).
- **`voce.html`:** pagina minima di prova (microfono e casse), protetta da `DASHBOARD_KEY`. Non è l'HUD.

## L'idea di fondo: una linea del tempo

La regola del "confermo" dipende dai **tempi**: quando Jarvis ha finito di parlare e quando è iniziata la frase di
Stefano. La trascrizione di Gemini dice *cosa* è stato detto, non *da quando*. Per questo il server tiene una sua linea
del tempo:

- **Jarvis parla** dal primo audio di un turno fino alla fine della riproduzione. La fine è la più tarda tra la stima
  del server (durata dell'audio mandato, accodato a quello già in riproduzione, più un margine di rete) e il segnale
  `playback_done` del browser. Un'interruzione chiude subito l'intervallo.
- **Stefano parla:** l'inizio e la fine di ogni frase li segna il rilevatore di voce del server (`vad.py`). Ogni pezzo
  di `input_transcription` viene attaccato alla frase aperta, oppure all'ultima chiusa da poco, perché la trascrizione
  arriva in ritardo. Un pezzo senza frase ha inizio sconosciuto e non può mai confermare.

La conferma la decide il codice leggendo questa linea del tempo, mai il modello.

### La regola del "confermo", per intero

`conferma_vocale(codice)` conferma sul canale voce **solo se tutte** queste condizioni sono vere:

1. c'è **una sola** azione in attesa, e il codice è il suo. Con due o più la risposta è `ambiguous`, con l'elenco
   e l'indicazione di chiedere quale annullare;
2. esiste una frase di Stefano che **inizia dopo l'ultimo cambiamento dell'elenco delle attese** (aggiunta,
   annullamento, conferma, scadenza). Così un "confermo" detto quando le attese erano due non vale per quella rimasta;
3. quella frase **non inizia mentre Jarvis parla, né entro 0,5 s dalla fine del suo audio**, e inizia **dopo che
   Jarvis ha parlato** dall'ultimo cambiamento (ha letto l'azione precisa o, per la seconda conferma, l'ha ripetuta);
4. la frase contiene "confermo" e nessuna parola di rifiuto (`policy/phrases.py`);
5. se la frase non c'è ancora, si aspetta al massimo **1,5 s** la trascrizione in ritardo, poi `not_confirmed`.

Le conferme sono **solo a voce**: la dashboard vede e annulla, non conferma. Le azioni **high** (comprese le sessioni
root e gli script) vogliono **due conferme a voce separate**: la prima risponde `waiting` e conta come cambiamento
dell'elenco, quindi la seconda vale solo per una frase nuova, iniziata dopo, e dopo che Jarvis ha ripetuto l'azione in
breve. Una frase sola non conferma mai due volte. Per uno script Jarvis legge solo scopo e sha256 breve; il testo
completo resta in dashboard e in `logs/scripts/`.

**Eco:** se "confermo" compare nella trascrizione di **Jarvis** (`output_transcription`, accumulata per turno, anche
spezzata tra due pezzi), tutte le azioni in attesa vengono **annullate** e il registro scrive `ECHO_CONFERMO`.

**Annullare a voce:** `annulla_azione(codice)` annulla quella sola azione e non conferma mai niente. Annullare è sempre
sicuro, quindi non serve la parola "confermo".

**Tentativi non riusciti:** finiscono nel registro (`VOICE_NOT_CONFIRMED`, con il motivo, senza il testo), così
misuriamo gli errori di trascrizione.

## Struttura

```
jarvis/voice/
  timeline.py      linea del tempo (Jarvis parla / frasi di Stefano con le trascrizioni). Logica pura, orologio iniettabile
  confirm.py       la regola del "confermo", l'ambiguità, l'annullamento a voce, l'eco nella trascrizione di Jarvis
  transcript.py    pulizia e de-duplica delle trascrizioni (da Mark LV), testo accumulato per turno
  vad.py           rilevatore di voce locale sul microfono (silero_vad.onnx): inizio e fine delle frasi
  echo.py          EchoGuard (da Mark LV) per la coda dell'eco
  wake.py          "Hey Jarvis" (openWakeWord) in un thread, modelli da file locali
  engine.py        contratto comune dei motori (4 metodi + eventi), da providers/base.py
  live_models.py   scala [gemini-3.8-live, gemini-3.1-flash-live-preview] e pause
  live.py          motore Live: Charon, trascrizione it-IT + vocabolario, ripresa della sessione, compressione,
                   campi facoltativi da togliere, guardiano dei silenzi
  fallback.py      motore di riserva: vad → Groq STT (it, vocabolario) → jarvis.llm → Piper, frase per frase
  emergency.py     emergenza: faster-whisper caricato SOLO all'ingresso, comandi corti, solo letture e low, voce Piper
  tools.py         dichiarazioni degli strumenti + smistamento verso hub / ops / memoria / camera
  prompt.py        costruisce il prompt (persona, regole, strumenti, limiti, memoria, ora)
  prompt.txt       in italiano, senza mai la parola "confermo"; niente frasi fisse: l'intento e qualche esempio
  usage.py         registro della quota in state/voice_usage.jsonl: ora, modello, durata, errore (niente chiave né testo)
  session.py       VoiceSession: un microfono alla volta, stati, scelta del motore (Live → riserva → emergenza),
                   interruzione, addormentamento dopo 120 s
jarvis/web/routes_voice.py     WebSocket /audio
jarvis/web/static/voce.html    pagina minima di prova, protetta da DASHBOARD_KEY
jarvis/policy/untrusted.py     testo da fuori marcato come dato (da core/outcome.py)
jarvis/policy/redact.py        filtro dei segreti sui risultati degli strumenti
jarvis/brain/memory.py, web_search.py
NOTICE                         credito a Mark LV di FatihMakes, CC BY-NC 4.0
```

**Configurazione:** in `config.yaml` arriva una sezione `voice:`. Contiene:
- modelli Live, voce `Charon`, lingua `it-IT` e vocabolario (Jarvis, Stefano, pve, pve2, nodo1, nodo2, linuxserver,
  servizi, opnsense, ncpa, docker, jellyfin, NAS, confermo…);
- margine di conferma 0,5 s, attesa per la trascrizione in ritardo 1,5 s;
- 120 s prima di dormire, `barge_in: false`;
- riserva: modello Groq e voce Piper;
- il blocco `persona:`.

**Modelli fuori da git**, solo da leggere per il servizio:
- `models/whisper/`: copia del modello `small` del v1;
- `models/openwakeword/`: copiati dal venv del v1, compreso `silero_vad.onnx`;
- `voices/it_IT-paola-medium.onnx`.

## Differenze rispetto al piano

- `cerca_web` usa solo DuckDuckGo: niente grounding Gemini, per non consumare la quota testo.
- Riserva ed emergenza non sono modalità: a ogni turno si usa la strada migliore (Groq, poi Whisper; `llm.py`, poi i comandi).
- Non scritti perché nessuno li usa: messaggio `hello`, `level` e `phase` (arrivano con l'HUD), `/api/voice/status`.

## Ordine di scrittura

Ogni punto si chiude con i suoi test verdi prima del successivo.

1. **Regole pure:** `timeline.py`, `confirm.py`, `transcript.py`, ritocchi a `policy/phrases.py` e
   `policy/confirmations.py` (ora dell'ultimo cambiamento dell'elenco), `NOTICE`. Test 1–16 e 20–25 qui sotto.
2. **Filtri dei dati:** `policy/redact.py`, `policy/untrusted.py`.
3. **Dipendenze e modelli:** venv del servizio e copia dei modelli dal v1, con una frase prima di ogni copia.
4. **Audio locale:** `echo.py`, `wake.py`, `vad.py`.
5. **Scala e quota:** `live_models.py`, `usage.py`.
6. **Strumenti e prompt:** `tools.py`, `prompt.py`, `prompt.txt`.
7. **Motore Live:** `engine.py`, `live.py` (test 19).
8. **La sessione:** `session.py`, `routes_voice.py`, messaggi nuovi in `docs/protocollo-ws.md`.
9. **Pagina di prova:** `voce.html` (con `DASHBOARD_KEY`).
10. **Riserva:** `fallback.py` (test 17).
11. **Emergenza:** `emergency.py` (test 18).
12. **Memoria e ricerca:** `brain/memory.py`, `brain/web_search.py`.

## Test della regola del "confermo"

**Tempi**
1. Una sola azione in attesa; la frase di Stefano inizia ≥ 0,5 s dopo la fine dell'audio di Jarvis e contiene
   "confermo": conferma sul canale voce.
2. La frase inizia **mentre Jarvis parla**: niente conferma, e l'attesa resta com'era.
3. Il margine al limite: +0,3 s rifiutata, +0,5 s esatti accettata.
4. La fine dell'audio è `playback_done` se arriva più tardi della stima; senza `playback_done` vale la stima;
   un'interruzione chiude l'audio in quell'istante.
5. Una frase iniziata prima che l'azione andasse in attesa non conta.
6. Trascrizione in ritardo: se arriva entro 1,5 s è accettata, dopo no.
7. Pezzi di frasi diverse non si sommano ("con…" + "…fermo"); un pezzo di trascrizione senza frase non conferma.

**Contenuto**

8. "Confermo" solo nella trascrizione di Jarvis non vale mai come conferma di Stefano.
9. "non confermo", "confermo… no, aspetta", "annulla": niente conferma.
10. "Confirmo", "confermato", "conferma": niente conferma, ma il tentativo resta nel registro.
11. `conferma_vocale` senza che Stefano abbia parlato: niente conferma.

**Eco**

12. "Confermo" nella trascrizione di Jarvis annulla tutte le attese e scrive `ECHO_CONFERMO`. Funziona con la parola
    spezzata ("confer" + "mo"), con maiuscole e punteggiatura; non scatta per "conferma" o "confermare".
13. Dopo quell'annullamento, un "confermo" di Stefano risponde `expired`.

**Più azioni in attesa**

14. Con due o più attese `conferma_vocale` risponde `ambiguous` con l'elenco (codice, entità, azione) e
    l'indicazione di chiedere quale annullare; non conferma niente, anche se nella frase c'è "confermo".
15. Una sola attesa, ma il modello passa un altro codice: niente conferma.

**Rischio**

16. Medium: una conferma a voce. High: la prima conferma risponde `waiting`; la stessa frase non vale una seconda volta;
    una frase nuova senza la ripetizione di Jarvis non vale; l'azione parte alla seconda conferma valida.

**Motori** (nei punti 7, 10 e 11)

17. I test 1–13 girano anche con il motore di riserva: la "trascrizione di Jarvis" è il testo dell'LLM, quella di
    Stefano arriva da Groq.
18. Emergenza: solo letture e azioni low; ciò che chiede conferma non si tocca.
19. La configurazione Live contiene `language_codes=["it-IT"]` e il vocabolario con "confermo". Il prompt finito e le
    dichiarazioni degli strumenti non contengono mai la parola: Jarvis chiede la conferma con parole sue, sempre con
    "conferma", e il prompt dà solo esempi da non ripetere alla lettera.

**Annullamento a voce**

20. Con due attese, `annulla_azione(codice)` annulla solo quella; l'altra resta intatta, con i suoi canali.
21. Dopo l'annullamento ne resta una: il "confermo" detto **prima** dell'annullamento non vale per quella rimasta.
22. Un "confermo" nuovo, iniziato dopo l'annullamento e dopo la fine della risposta di Jarvis + 0,5 s, conferma quella
    rimasta.
23. `annulla_azione` con un codice inesistente risponde `expired` e non cambia niente.
24. `annulla_azione` non conferma mai: i canali già ricevuti dall'altra azione non cambiano.
25. Annullare funziona anche con una sola attesa e non richiede la parola "confermo".
