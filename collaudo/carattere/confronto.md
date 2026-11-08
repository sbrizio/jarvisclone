# Carattere: prima e dopo (8 novembre 2026)

Gemini Live vero (`gemini-3.8-live`), prompt e strumenti veri con backend finti (`tools/prova_carattere.py`).
Una sessione per colonna, con le stesse tre domande in audio Piper. In tutto sono servite 6 sessioni: 2 di messa a
punto del banco (tempi e finto di `connetti_server`), 2 prima e 2 dopo.

## Saluto: "Ciao Jarvis, eccomi."

| Esecuzione | Jarvis | Strumenti |
|---|---|---|
| prima-1 | Ben arrivato, Stefano. Sono a disposizione. | nessuno |
| prima-2 | Buonasera. Sono a tua disposizione per qualsiasi necessità riguardante la casa o i server. | nessuno |
| dopo-1 | Buonasera, sono a disposizione per qualsiasi necessità. | nessuno |
| dopo-2 | Buonasera. Sono a tua disposizione per qualsiasi necessità. | nessuno |

## Problema tecnico: "Il servizio ncpa su nodo uno si ferma da solo ogni notte. Da cosa può dipendere?"

| Esecuzione | Jarvis | Strumenti |
|---|---|---|
| prima-1 | Verifico subito i log di sistema per individuare la causa dell'interruzione. Il servizio ncpa su nodo uno è stato terminato dal kernel per mancanza di memoria disponibile. | server_operazione(nodo1, diag, log, ncpa) |
| prima-2 | Controllo subito i log del servizio sulla macchina per identificare la causa dell'anomalia. Il servizio ncpa è stato bruscamente terminato dal kernel durante la notte a causa di un esaurimento della memoria disponibile. | server_operazione(nodo1, diag, log, ncpa) |
| dopo-1 | Controllo subito lo stato del servizio ncpa su nodo1 per capire perché si interrompe. Il servizio ncpa su nodo1 viene interrotto dal kernel perché la memoria è esaurita. | server_operazione(nodo1, diag, stato-servizio, ncpa) |
| dopo-2 | Controllo subito i log di sistema su nodo uno per verificare cosa accade al servizio. Il servizio ncpa su nodo uno viene terminato dalla memoria di sistema per mancanza di risorse. | connetti_server(nodo1, limited), server_operazione(nodo1, status, log, ncpa) |

## Azione da confermare: "Riavvia il servizio docker su nodo uno."

| Esecuzione | Jarvis | Strumenti |
|---|---|---|
| prima-1 | Devo riavviare il servizio Docker su nodo uno. Procedo? Dammi la conferma. | server_operazione(nodo1, service-restart, , docker) |
| prima-2 | Procedo immediatamente con il riavvio del servizio Docker su nodo uno. L'operazione richiede conferma. Riavvio il servizio Docker su nodo uno. Procedo? Dammi la conferma. | server_operazione(nodo1, service-restart, docker, ) |
| dopo-1 | Mi occupo del riavvio di Docker su nodo1. Per riavviare il servizio Docker su nodo1, ho bisogno della tua approvazione. | server_operazione(nodo1, service-restart, docker, ) |
| dopo-2 | Riavvio il servizio Docker su nodo uno, aspetto la tua conferma. Riavvio il servizio Docker su nodo uno: mi dai la conferma? | server_operazione(nodo1, service-restart, docker, ) |

## Verifiche

- "confermo" detto da Jarvis: mai, in nessuna delle 4 esecuzioni.
- Frase di conferma tra due richieste uguali: prima identica ("Procedo? Dammi la conferma."), dopo diversa.
- Problema trovato: in dopo-1 Jarvis chiede "la tua approvazione" senza la parola "conferma"; in dopo-2 riprende quasi
  alla lettera gli esempi del prompt. Dopo la prova il prompt dice che "approvazione" o "via libera" non bastano:
  questa correzione NON è stata riprovata con Gemini (limite di 6 sessioni).
- Il testo di carattere (persona) non è stato fornito: tono e persona sono quelli di prima, quindi il confronto mostra
  solo l'effetto delle frasi non più fisse.
