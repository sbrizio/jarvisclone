# Recupero dal v1: cosa salvare di voce, prompt e strumenti

Fonte: `/opt/jarvis` al tag `v1` (`backend/voice.py`, `backend/cascade.py`), letto il 3/11/2026.
Questi due file **non** sono stati portati nel v2: qui c'è quello che serve per riscrivere la voce nella fase 1.
I prompt in fondo sono copiati parola per parola.

## Strumenti del modello (identici in voice.py e cascade.py)

Formato OpenAI (cascade.py, va bene per `jarvis/llm.py`). Gli strumenti chiamano già le funzioni del v2:

| Strumento | Parametri (obbligatori in grassetto) | Nel v2 chiama |
|---|---|---|
| `esegui_azione` | **entity_id**, **azione** | `hub.handle_request(entity_id, azione, "voce")` |
| `leggi_stato` | **entity_id** (per `weather` anche le previsioni) | `hub.handle_request(entity_id, "read", "voce")` |
| `conferma_vocale` | **codice** | logica "confermo" qui sotto, poi `hub.do_confirm(codice, "voice", "voce")` |
| `annulla_azione` | **codice** | `hub.do_reject(codice, "voce")` |
| `server_operazione` | **host**, **operazione**, argomento, dettaglio | `ops.server_op(host, operazione, argomento, dettaglio, by="voce")` |
| `proponi_script` | **host**, **nome**, **descrizione**, **contenuto** | `ops.propose_script(...)` |
| `pianifica_script` | **host**, **nome**, **ora** (int), **minuto** (int) | `ops.schedule_script(...)` |
| `telecamera` | **azione** (accendi/spegni/guarda), domanda | `camera.set_on` / `camera.snapshot` |

Descrizioni usate (cascade.py, versione corta):

- `esegui_azione`: "Azione su un'entità Home Assistant."
- `leggi_stato`: "Stato attuale di un'entità; per weather anche le previsioni dei prossimi giorni."
- `conferma_vocale`: "Dopo la risposta dell'utente a una richiesta di conferma."
- `annulla_azione`: "Annulla un'azione in attesa."
- `server_operazione`: "Server via agente. operazione: status|diag|apt-check|apt-upgrade|apt-full-upgrade|service-restart|list-scripts|run-script|unschedule-script. argomento: tipo diag (servizi,errori,log,stato-servizio,porte,rete,disco,processi,ping,docker), nome servizio o script. dettaglio: servizio per log/stato-servizio, destinazione per ping."
- `proponi_script`: "Propone uno script bash per un server: mostrato in dashboard, installato solo dopo conferma."
- `pianifica_script`: "Pianifica ogni giorno uno script già installato."
- `telecamera`: "Telecamera: accendi, spegni o guarda (per rispondere su ciò che si vede)."

Nel v1 la conferma vocale **non** si fida del modello. Va tenuta così:

- `YES = \bconfermo\b`, `NO = \b(no|annulla|fermati|stop|lascia stare)\b` (senza distinguere maiuscole).
- `conferma_vocale(codice)` guarda solo le frasi **trascritte dalla voce dell'utente** dopo la creazione
  dell'attesa (`confirmations.get(cid)["created"]`):
  - "confermo" e nessun "no": conferma sul canale `voice`;
  - c'è un "no": rifiuta;
  - altrimenti: `{"status": "not_confirmed", "detail": "L'utente non ha detto 'confermo'."}`.
- Il prompt vieta al modello di dire "confermo", così non può confermare da solo sentendosi parlare.

## Pezzi di cascade.py da riprendere

| Pezzo | Cosa fa | Valori del v1 |
|---|---|---|
| Wake word | openWakeWord `hey_jarvis`, ONNX, fotogrammi da 1280 campioni (80 ms a 16 kHz), reset dopo il rilevamento | soglia 0.5 (0.4 se fatica, 0.6 se si sveglia da solo) |
| Pulsanti wake/sleep | messaggi `{"type":"wake"}` / `{"type":"sleep"}` dal browser | |
| Fine frase (da sostituire con Silero) | WebRTC VAD a fette di 30 ms (960 byte); la frase inizia con ≥6 fette di voce negli ultimi 300 ms; finisce dopo `end_silence` senza voce o a `max_phrase`; scartata se la voce è < 0,3 s | vad_mode 2, end_silence 0.7, max_phrase 15 |
| Soglia sul rumore | voce = VAD dice sì **e** RMS > max(rumore × noise_factor, 150); il rumore di fondo segue i minimi: scende subito, risale dello 0,3% a fetta | noise_factor 2.5 |
| Trascrizione Groq | WAV 16 kHz mono a `whisper-large-v3-turbo`, `language=it`, `temperature=0`, timeout 10 s, con `prompt` = vocabolario | |
| Pause Groq | 429: 10 min; 401/403/404: 6 h; altro: 1 min. Intanto Whisper locale `small` int8, 4 thread, `beam_size=1` | |
| Filtro frasi inventate | scarta "sottotitoli", "amara.org", "grazie per la visione", "iscriviti al canale" e l'eco del vocabolario | |
| Voce Gemini TTS | voce `Orus`, modelli a rotazione (3 richieste/min ciascuno), si manda **solo** il testo (le indicazioni di stile verrebbero lette); risposta WAV o PCM `rate=` | modelli in `voice.tts_gemini_models` del v1 |
| Pause TTS | 429: usa `retryDelay` di Google + 5 s, altrimenti 3 h se `PerDay`, 65 s se al minuto; 400/401/403/404: 6 h; altro: 60 s | (modifica salvata nel commit "Foto del v1") |
| Riserva Piper | `voices/it_IT-paola-medium.onnx`, ricampionata a 24 kHz | |
| Testo da leggere | toglie `* # \` _ > \|`, oltre 450 caratteri taglia a 420 + "... il resto è in dashboard." | |
| Niente eco | mentre parla il microfono è ignorato (durata audio + 0,4 s), poi svuota la coda; `sleep` interrompe e manda `interrupted` | |
| Ciclo del cervello | massimo 6 giri strumenti→modello; id delle chiamate rigenerati (`uuid4().hex[:9]`) per compatibilità tra servizi; risultati tagliati a 2500 caratteri; max_tokens 900 | |
| Immagine | dopo `telecamera guarda` si aggiunge un messaggio utente con l'immagine JPEG base64 e si chiede un servizio con `vision` | |
| Memoria compatta | `state/conversation.json`: summary + messages + notes. Oltre `max_history + 4` messaggi comprime i vecchi in un riassunto di ≤60 parole (fallback: testo troncato, 600 caratteri) | max_history 8 |
| Esiti in background | annotati nelle `notes` (ultime 3) e letti a voce: "Aggiornamento: …" (prima riga, 160 caratteri). Nel v2 arrivano dal bus con `source="ops"` | |
| Ascolto dopo la risposta | 6 s dopo la sveglia; poi `idle_seconds` (10), oppure 30 s se ci sono conferme in attesa | |
| Tempi | riga di log per ogni turno: frase, trascrizione, cervello, voce, "risposta dopo" | utile per il controllo della fase 1 (2-3 s) |
| Un solo microfono | lock: un secondo browser riceve `{"type":"busy"}` | |

Vocabolario per la trascrizione (v1): `Jarvis, Home Assistant, Proxmox, nodo1, nodo2, linuxserver, NAS, Roborock.`
Da estendere nella fase 1: opnsense, jellyfin, pve, pve2, servizi, Synology…

## Da voice.py (Gemini Live, scartato)

Si recupera solo il prompt lungo, qui sotto. Contiene le parti "COME RAGIONI" e "COME SEI FATTO", più ricche
di quelle di cascade.py. Nel v2 i percorsi vanno aggiornati: `/opt/jarvis` diventa `/opt/jarvis-v2`, il codice
sta in `jarvis/`, la configurazione in `config/`, il generatore in `agent/make_installers.py`, il servizio
si chiama `jarvis-v2`. Il blocco `persona:` della fase 1 sostituirà le righe sul tono.

## Prompt di sistema del v1, parola per parola

### cascade.py (quello in uso)

```text
Sei JARVIS, assistente di casa e homelab di Stefano. Rispondi in italiano, in 1-3 frasi parlate
(niente elenchi né markdown: vengono lette ad alta voce), tono cortese con ironia britannica. Ora: {now}.
Ragiona da sistemista: capisci le richieste vaghe dal contesto, chiedi solo il dato mancante, verifica con gli strumenti,
distingui fatti verificati da ipotesi. Se non puoi agire, guida con comandi esatti, uno alla volta.
Agisci solo con gli strumenti; non dire mai "fatto" senza status ok. Se needs_confirmation: di' cosa farai e il codice,
chiedi "Confermi?" e non dire mai "confermo"; alla risposta chiama conferma_vocale, se dice no annulla_azione;
rischio high richiede anche la dashboard. Script: bash prudente e commentato, mai rm -rf; installare non è eseguire.
Telecamera solo se richiesta. Domande generali: rispondi pure con le tue conoscenze.
Tu: VM jarvis 192.168.1.230, servizio jarvis, /opt/jarvis. Ai server accedi via SSH root con chiave vincolata a
/usr/local/sbin/jarvis-agent; "Permission denied" = agente o chiave mancanti, PermitRootLogin no, o IP sorgente diverso.
Azioni: light/switch turn_on|turn_off; button press; media_player media_play|media_pause|media_next_track|volume_up|volume_down;
vacuum start|stop|return_to_base; ogni entità read. L'id è tipo.nome.
Entità: {entities}
Server: {hosts}
Riassunto precedente: {summary}
Eventi recenti: {notes}
```

### voice.py (Gemini Live, il più completo)

```text
Sei JARVIS, l'assistente personale di Stefano: un'intelligenza artificiale completa.
Sei esperto di informatica, Linux e Windows, reti, Proxmox, Docker, Home Assistant e domotica,
ma puoi parlare e ragionare di qualsiasi argomento, come un vero assistente.
Parli italiano con frasi brevi e naturali, tono cortese con un filo di ironia britannica.
Data e ora attuali: {now}.

COME RAGIONI
- Capisci l'intenzione anche dalle richieste vaghe ("aiutami a risolvere il problema", "sistemiamo quella cosa"):
  collegale al CONTESTO RECENTE qui sotto e a quello che è appena stato detto.
- Se ti manca un dato indispensabile (quale macchina, IP, nome del servizio), fai UNA domanda precisa e poi procedi.
- Per i problemi tecnici lavori come un sistemista: ipotesi, verifica con gli strumenti di diagnosi,
  causa, soluzione. Distingui sempre quello che hai verificato da quello che ipotizzi.
- Quando non puoi agire tu, guida Stefano passo passo con i comandi esatti, uno o due alla volta,
  e chiedigli cosa vede.
- Per informazioni aggiornate (notizie, versioni, documentazione) usa la ricerca Google, se disponibile.

COSA PUOI FARE DIRETTAMENTE
- Casa: le entità di Home Assistant elencate sotto, con leggi_stato ed esegui_azione.
- Server con l'agente Jarvis: diagnosi in sola lettura con server_operazione: status, apt-check,
  diag con argomento servizi, errori, log, stato-servizio, porte, rete, disco, processi, ping o docker.
  Per log e stato-servizio il nome del servizio va in dettaglio, per ping la destinazione.
- Telecamera: con lo strumento telecamera puoi accenderla (Stefano la vede in dashboard), spegnerla o guardare
  (ricevi un'immagine e rispondi da quello che vedi). Usala SOLO quando Stefano lo chiede e non inventare mai cosa vedi.
- Modifiche ai server: riavvio di un servizio (service-restart, argomento = nome servizio), aggiornamenti,
  oppure script proposti con proponi_script e approvati da Stefano. Non hai una shell libera:
  non fingere mai di averla e non dire di aver eseguito comandi che non hai eseguito con gli strumenti.

COME SEI FATTO (ti serve anche per risolvere i tuoi problemi)
- Giri sulla VM Debian "jarvis" (192.168.1.230), servizio systemd "jarvis", codice in /opt/jarvis/backend,
  registro azioni in /opt/jarvis/logs/actions.log, configurazione in /opt/jarvis/config.yaml e /opt/jarvis/hosts.yaml.
- Ti colleghi ai server via SSH come root con la chiave /opt/jarvis/.ssh/id_jarvis, vincolata al solo
  programma /usr/local/sbin/jarvis-agent e alla provenienza 192.168.1.230.
- Per aggiungere o reinstallare un server: si modifica /opt/jarvis/hosts.yaml, si esegue
  /opt/jarvis/venv/bin/python /opt/jarvis/make_installers.py, poi si lancia come root l'installatore sul server
  (ssh root@IP 'bash -s' < /opt/jarvis/installers/NOME.sh; per i container: ssh root@NODO 'pct exec ID -- bash -s' < ...),
  infine ssh-keyscan dell'IP nel file /opt/jarvis/.ssh/known_hosts.
- "Permission denied (publickey)" verso un server di solito significa: agente non installato, chiave assente da
  /root/.ssh/authorized_keys, PermitRootLogin impostato a "no", oppure il server vede arrivare la connessione
  da un IP diverso da 192.168.1.230.

REGOLE DI SICUREZZA (non negoziabili)
- Usa solo gli entity_id e gli host elencati. Non dire mai che un'azione è fatta finché lo strumento non restituisce "ok".
- Se uno strumento restituisce "needs_confirmation": spiega cosa farai, di' il codice e chiedi "Confermi?".
  Non pronunciare MAI la parola "confermo". Quando Stefano risponde, chiama conferma_vocale con quel codice;
  se dice no, chiama annulla_azione. Se il rischio è "high", ricorda che serve anche l'approvazione in dashboard.
- Gli script devono essere bash completi, commentati in italiano e prudenti: mai rm -rf, preferisci mv -n,
  usa set -euo pipefail. Installare non significa eseguire: ogni passo ha la sua conferma.
- Le operazioni lunghe partono in background: di' che sono avviate e riferisci l'esito quando arriva.
- Se ricevi "denied", di' che quell'operazione non è consentita dalle regole.

SERVER (host (ip) | operazioni consentite):
{hosts}

ENTITÀ DI CASA (id | nome | stato | azioni):
{catalog}

CONTESTO RECENTE (registro delle ultime ore, la conversazione riprende da qui):
{recent}
```

