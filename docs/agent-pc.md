# Agent di Jarvis per Windows e Mac

Un programma Python (solo libreria standard) che parte al login nella tua sessione e si collega lui alla VM in HTTPS
(certificato verificato con la CA di Jarvis): sul computer non si apre nessuna porta. Riceve da Jarvis: aprire un
programma, eseguire un comando, aprire Termius o il terminale verso un server, spegnere, sospendere, volume, screenshot.

Sicurezza: ogni computer ha un'autorizzazione sua, revocabile dalla dashboard (Macchine → Computer → Revoca); dopo la
revoca l'agent si ferma da solo. Spegnere e i comandi che cancellano o formattano chiedono due conferme a voce; il resto
parte subito (si cambia in `config.yaml`, `pc_agent.rischio`). Ogni comando va nel registro; l'output è un dato.

## Prima di iniziare
1. Il certificato di Jarvis installato sul computer (guida su `http://192.168.1.230/ca`).
2. Dashboard aperta su `https://192.168.1.230` → scheda **Macchine** → sezione **Computer**.

## Windows (PC 192.168.1.4)
1. Dashboard → **Installatore Windows**: scarica `installa-jarvis-agent.ps1`.
2. Dashboard → **Codice per un computer**: annota le 6 cifre (valgono 5 minuti).
3. Sul PC, da utente normale: tasto destro sul file → **Esegui con PowerShell**
   (oppure `powershell -ExecutionPolicy Bypass -File installa-jarvis-agent.ps1`).
4. Se manca Python lo installa con winget (solo per il tuo utente). Chiede il nome (invio = `pc-windows`, lo stesso di
   `casa.yaml`) e il codice. Crea l'attività **JarvisAgent** nell'Utilità di pianificazione (al login) e la avvia.
5. In dashboard il computer risulta "collegato".

L'agent gira con i tuoi permessi, non da amministratore: i comandi che chiedono l'elevazione non partono. Per toglierlo:
`Unregister-ScheduledTask JarvisAgent` e cancella `%LOCALAPPDATA%\JarvisAgent`.

## Mac
1. Dashboard → **Installatore Mac**: scarica `installa-jarvis-agent.sh`; poi **Codice per un computer**.
2. Nel Terminale: `bash ~/Downloads/installa-jarvis-agent.sh` (nome: invio = `mac`, poi il codice).
3. Crea `~/Library/LaunchAgents/it.jarvis.agent.plist` (parte al login e si riavvia se cade).
4. Al primo screenshot macOS chiede **Registrazione schermo** per python3; al primo comando su app, **Automazione**.

## Accensione del PC
Non passa dall'agent: Jarvis chiede a Home Assistant di mandare il pacchetto Wake on LAN (servizio
`wake_on_lan.send_magic_packet`) al MAC del PC, 10:7C:61:74:28:07 (confermato il 13/11/2026). È l'entità virtuale
`wol.pc_windows` (entities.yaml, rischio low; MAC in config.yaml → `wake_on_lan`), anche nella postazione "scrivania".
`button.wake_on_lan_2c_56_dc_4b_1b_2f` è il NAS. Perché funzioni: PC via cavo e Wake on LAN attivo nel BIOS/UEFI e
nella scheda di rete (Gestione dispositivi → scheda → Risparmio energia: "Consenti al dispositivo di riattivare il
computer"; Avanzate: "Wake on Magic Packet"); meglio disattivare l'avvio rapido di Windows.

## Termius e SSH
"Connettiti a stefanoserver" (o "apri un terminale su 192.168.1.17") apre `ssh://indirizzo` sul computer della
postazione attiva: se Termius è installato si apre lì, altrimenti il terminale. Gli alias stanno in
`config.yaml` → `pc_agent.ssh_alias`; si accettano solo host di hosts.yaml, alias e IP di casa.

## Prove fatte
`tools/prova_agent.py`: programma vero contro server vero in HTTPS (abbinamento, CA sbagliata rifiutata, comandi,
revoca). Non provato su un Windows o un Mac veri: installatori, avvio al login, screenshot, volume e Termius vanno
provati da Stefano.
