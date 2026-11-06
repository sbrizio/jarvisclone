# Avanzamento finale v2 (istruzioni: /opt/jarvis/docs/finale-v2.md)

Regole: niente `git push`; commit solo con test verdi; porta 8001 fino al collaudo; `.claude/settings.json` resta fuori
dai commit di questo lavoro (vedi `docs/da-eseguire-come-root.md`).

## Blocco A: fatto
Tempi nel registro (`TIMING`, solo fase e durata): `primo_audio` (fine frase → primo audio), `live_fredda`/`live_calda`,
`strumento_<nome>`, `llm_<servizio>`, pause del router (`LLM_PAUSE`). Test: `tests/test_tempi.py`.
La misura vera dei 4-5 s arriva col collaudo (E.3).

## Blocco C: fatto
`jarvis/shell.py`, strumenti `connetti_server`, `esegui_comando`, `chiudi_sessione`, `POST /api/root/close`,
`tools/prepara-chiave-root.sh`, test `tests/test_shell.py`. Tutti gli host restano `access: limited`.
Scostamento: `user_limited` ha default `root`, perché l'agente vive nelle authorized_keys di root sugli host: con
`jarvis` lo stato di tutti i server si romperebbe. Da riempire: `jarvis.never_stop_vmids` (VMID di opnsense, non trovata).

## Blocco B: fatto
Già scritti nel lavoro precedente e verificati: `routes_voice`, `voce.html`, `session.py`, riserva, emergenza, memoria,
ricerca, esiti in background filtrati. Corretto: l'annuncio della riserva si ripeteva a ogni risveglio.
