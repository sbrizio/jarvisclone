# Chiamate, messaggi e timer con i Comandi rapidi dell'iPhone

## Cosa permette davvero iOS (verificato il 13/11/2026)
- Un server non può avviare una chiamata né mandare un messaggio su iPhone.
- L'app Home Assistant può mandare una notifica con la chiave `shortcut`: **toccandola** parte il Comando rapido
  indicato, con i valori passati da Jarvis; finito, HA riceve l'evento `ios.shortcut_run` (success, failure, cancelled).
  Il tocco serve sempre: è anche la sicurezza. Fonte: companion.home-assistant.io/docs/integrations/siri-shortcuts/
- Le automazioni personali dei Comandi rapidi possono partire senza conferma ("Esegui immediatamente"), ma tra i loro
  inneschi non c'è "ricevo una richiesta da un server". Solo iOS 27 aggiunge l'innesco "Notifica di un'app": nella beta
  i filtri su titolo e testo non funzionano, quindi qualsiasi notifica di HA lo farebbe partire. Per chiamate e
  messaggi **non** si usa: troppo facile partire per sbaglio.
- Da provare sul telefono: se l'azione "Chiama" parte subito o chiede conferma, e se "Invia messaggio" con
  "Mostra durante l'esecuzione" spento invia senza aprire Messaggi.

Quindi Jarvis promette solo questo: "ti ho mandato la notifica, tocca per chiamare".

## Cosa fa Stefano
1. In HA: Strumenti per sviluppatori → Azioni → cerca `notify.mobile_app_` e annota il nome del tuo iPhone.
   Scrivilo in `config/config.yaml` → `chiamate.notify` (es. `mobile_app_iphone_di_stefano`), poi riavvia il servizio.
2. In `config/rubrica.yaml` abilita i contatti (a sinistra come li dici, a destra il nome esatto nei Contatti).
3. Crea sull'iPhone tre Comandi rapidi, con questi nomi esatti (li trovi anche in `chiamate.comandi`):

### Chiama
- Ricevi **input** da Condividi foglio/ovunque (Jarvis passa un dizionario).
- *Ottieni valore del dizionario* per `contatto` → *Trova Contatti* dove Nome è il valore → *Chiama* il contatto.

### Manda messaggio
- *Ottieni valore del dizionario* per `contatto` e per `testo` → *Invia messaggio* (testo) a (contatto).
- Spegni "Mostra durante l'esecuzione" se vuoi che parta senza aprire Messaggi.

### Timer
- *Ottieni valore del dizionario* per `minuti` → *Avvia timer* per (minuti) minuti.

Prova: "Jarvis, metti un timer di 2 minuti" → arriva la notifica "Timer di 2 minuti: tocca per avviare".
