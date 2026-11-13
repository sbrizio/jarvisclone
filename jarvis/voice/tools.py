"""Strumenti del modello. Ogni azione passa da actions, ops o confirmations: qui non si tocca mai HA né SSH.

Tutti i risultati escono da run(): passano da redact, e l'output dei server (log, diagnosi) anche da untrusted.
"""
import asyncio
import logging
import re
import time
from typing import Callable

from jarvis import audit, calls, camera, events, house, machines, ops, pcs, shell
from jarvis.brain import deep, memory, web_search
from jarvis.policy.redact import redact
from jarvis.policy.untrusted import untrusted
from jarvis.voice.confirm import VoiceConfirmer
from jarvis.web import hub

log = logging.getLogger("jarvis.tools")
_S, _I = {"type": "STRING"}, {"type": "INTEGER"}


def _decl(name: str, description: str, required: list[str], **props) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "OBJECT", "properties": props, "required": required}}


DECLARATIONS = [
    _decl("leggi_stato", "Stato di un'entità di casa; per weather anche le previsioni.", ["entity_id"], entity_id=_S),
    _decl("esegui_azione", "Azione su un'entità di casa (entity_id completo, es. light.luci_camera). luminosita: "
          "percentuale 1-100, solo per light turn_on.", ["entity_id", "azione"], entity_id=_S, azione=_S,
          luminosita=_I),
    _decl("server_operazione",
          "Agente sui server. operazione: status, diag, apt-check, apt-upgrade, apt-full-upgrade, service-restart, "
          "list-scripts, run-script, unschedule-script. argomento: tipo di diag (servizi, errori, log, stato-servizio, "
          "porte, rete, disco, processi, ping, docker), servizio o script. dettaglio: servizio per log e "
          "stato-servizio, destinazione per ping.",
          ["host", "operazione"], host=_S, operazione=_S, argomento=_S, dettaglio=_S),
    _decl("proponi_script", "Propone uno script bash: si approva con due conferme a voce, installarlo non lo esegue.",
          ["host", "nome", "descrizione", "contenuto"], host=_S, nome=_S, descrizione=_S, contenuto=_S),
    _decl("pianifica_script", "Pianifica ogni giorno uno script già installato.",
          ["host", "nome", "ora", "minuto"], host=_S, nome=_S, ora=_I, minuto=_I),
    _decl("connetti_server", "Connessione a un server. livello: limited (agente) oppure root (solo se Stefano dice "
          "'come root').", ["host", "livello"], host=_S, livello=_S),
    _decl("esegui_comando", "Comando su un server, solo su richiesta di Stefano. livello root: dentro una sessione root "
          "aperta. livello limited: solo operazioni dell'agente.", ["host", "livello", "comando"],
          host=_S, livello=_S, comando=_S),
    _decl("chiudi_sessione", "Chiude la sessione root su un host.", ["host"], host=_S),
    _decl("computer", "Agisce sul computer di Stefano (Windows o Mac, con l'agent). azione: programma (argomento: nome del "
          "programma), comando (riga di comando), ssh (apre Termius o il terminale verso un host, un alias o un IP di casa), "
          "spegni, sospendi, volume (su, giù, muto o 0-100), screenshot. computer: vuoto = quello della postazione attiva.",
          ["azione"], azione=_S, argomento=_S, computer=_S),
    _decl("telefono", "iPhone di Stefano tramite i Comandi rapidi: manda una notifica, parte quando Stefano la tocca. "
          "azione: chiama, messaggio, timer. contatto: solo quelli della rubrica. testo: per messaggio. minuti: per timer.",
          ["azione"], azione=_S, contatto=_S, testo=_S, minuti=_I),
    _decl("elenca_macchine", "Elenco di tutte le macchine (hosts.yaml e Proxmox): livello, stato, sessioni root.", []),
    _decl("conferma_vocale", "Da chiamare quando Stefano risponde a una richiesta di conferma.", ["codice"], codice=_S),
    _decl("annulla_azione", "Annulla un'azione in attesa.", ["codice"], codice=_S),
    _decl("telecamera", "Telecamera, solo se richiesta. azione: accendi, spegni, guarda (ricevi un'immagine).",
          ["azione"], azione=_S, domanda=_S),
    _decl("dormi", "Torna ad aspettare 'Hey Jarvis'.", []),
    _decl("ricorda", "Salva un fatto utile. categoria: casa, lab, problemi, preferenze, note, esiti. Mai segreti "
          "né comandi.",
          ["categoria", "titolo", "testo"], categoria=_S, titolo=_S, testo=_S),
    _decl("cerca_memoria", "Cerca nelle note. Vuoto: le più recenti.", [], query=_S),
    _decl("dimentica", "Cancella una nota, solo se Stefano lo chiede. categoria facoltativa.", ["titolo"],
          titolo=_S, categoria=_S),
    _decl("attiva_scena", "Esegue una scena o una postazione della mappa della casa (es. salotto, scrivania). Ogni "
          "azione passa dalle regole: quelle medium e high restano in attesa di conferma.", ["nome"], nome=_S),
    _decl("salva_scena", "Salva una scena nuova chiesta da Stefano, senza eseguirla. azioni: passi separati da ';', "
          "ognuno 'entity_id azione [luminosita]', es. 'light.luci_soggiorno turn_on 60; media_player.salotto "
          "media_play'. frasi: modi di chiederla, separati da ';'.", ["nome", "azioni"], nome=_S, azioni=_S, frasi=_S),
    _decl("cerca_web", "Cerca sul web notizie o informazioni aggiornate.", ["query"], query=_S),
    _decl("approfondisci", "Parere di un modello più capace, solo per problemi tecnici difficili o ricerche "
          "complesse; mai per comandi o azioni. contesto: dati già raccolti (diagnosi, errori), senza segreti.",
          ["domanda"], domanda=_S, contesto=_S),
]

# Strumenti il cui risultato può contenere output dei server.
_SERVER_OUTPUT = {"computer", "elenca_macchine", "server_operazione", "proponi_script", "pianifica_script", "conferma_vocale", "esegui_comando",
                  "connetti_server", "chiudi_sessione"}


_PLAIN = re.compile(r"[a-z_]{1,24}|-?\d+(\.\d+)?")    # "on", "playing", "21.5": non possono contenere un ordine


def _house_text(value):
    """Stati di HA: quello che non è una parola o un numero (titoli dei media, testi liberi) arriva da fuori."""
    if isinstance(value, list):
        return [_house_text(v) for v in value]
    return untrusted("casa", value) if isinstance(value, str) and not _PLAIN.fullmatch(value) else value


def _scrub(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def safe_result(name: str, res: dict) -> dict:
    out = _scrub(res)
    if name in ("cerca_web", "cerca_memoria") and out.get("status") == "ok":
        source = "web" if name == "cerca_web" else "note"
        value = out["state"]
        out["state"] = [untrusted(source, v) for v in value] if isinstance(value, list) else untrusted(source, value)
    if name == "leggi_stato" and out.get("status") == "ok":
        for key in ("state", "adesso", "previsioni"):
            if key in out:
                out[key] = _house_text(out[key])
    if name in _SERVER_OUTPUT and out.get("status") in ("ok", "error"):
        for key in ("state", "detail"):
            if isinstance(out.get(key), str):
                out[key] = untrusted("server", out[key])
    return out


class ToolBox:
    declarations = DECLARATIONS
    by = "voce"                 # chi chiede: "voce" o "chat" (la chat non conferma mai)

    def __init__(self, confirmer: VoiceConfirmer, on_sleep: Callable[[], None]) -> None:
        self.confirmer = confirmer
        self.on_sleep = on_sleep
        self.image: tuple[bytes, str] | None = None     # foto da mandare al modello dopo il risultato

    async def _ops(self, fn, *args) -> dict:
        await events.publish(events.ev("tool", redact(f"{fn.__name__}: {' '.join(str(a) for a in args[:3] if a)}"), by=self.by))
        res = await asyncio.to_thread(fn, *args, by=self.by)
        await hub.report(res)
        return res

    async def _camera(self, azione: str, domanda: str) -> dict:
        if azione == "spegni":
            return await camera.set_on(False, "jarvis")
        if azione == "accendi":
            return await camera.set_on(True, "jarvis")
        if azione != "guarda":
            return {"status": "error", "detail": "azione: accendi, spegni o guarda"}
        img = await camera.snapshot()
        if not img:
            return {"status": "error", "detail": "nessuna immagine: telecamera non collegata o non risponde"}
        self.image = (img, domanda or "Descrivi cosa vedi.")
        return {"status": "ok", "state": "Immagine in arrivo: rispondi solo da quello che vedi davvero."}

    async def _dispatch(self, name: str, a: dict) -> dict:
        if name == "leggi_stato":
            return await hub.handle_request(a.get("entity_id", ""), "read", self.by)
        if name == "esegui_azione":
            extra = (a["luminosita"],) if a.get("luminosita") not in (None, "") else ()
            return await hub.handle_request(a.get("entity_id", ""), a.get("azione", ""), self.by, *extra)
        if name == "server_operazione":
            return await self._ops(ops.server_op, a.get("host", ""), a.get("operazione", ""),
                                   a.get("argomento", ""), a.get("dettaglio", ""))
        if name == "proponi_script":
            return await self._ops(ops.propose_script, a.get("host", ""), a.get("nome", ""),
                                   a.get("descrizione", ""), a.get("contenuto", ""))
        if name == "pianifica_script":
            return await self._ops(ops.schedule_script, a.get("host", ""), a.get("nome", ""),
                                   a.get("ora", -1), a.get("minuto", -1))
        if name == "connetti_server":
            return await self._ops(shell.connect, a.get("host", ""), a.get("livello", ""))
        if name == "esegui_comando":
            return await self._ops(shell.run_command, a.get("host", ""), a.get("livello", ""), a.get("comando", ""))
        if name == "computer":
            return await self._ops(pcs.request, a.get("azione", ""), a.get("argomento", ""), a.get("computer", ""))
        if name == "telefono":
            return await self._ops(calls.request, a.get("azione", ""), a.get("contatto", ""), a.get("testo", ""),
                                   a.get("minuti", ""))
        if name == "elenca_macchine":
            return await asyncio.to_thread(machines.describe)
        if name == "chiudi_sessione":
            return await self._ops(shell.close, a.get("host", ""))
        if name == "conferma_vocale":
            res = await self.confirmer.confirm(str(a.get("codice", "")))
            await hub.report(res)
            return res
        if name == "annulla_azione":
            res = self.confirmer.cancel(str(a.get("codice", "")))
            await hub.report(res)
            return res
        if name == "telecamera":
            return await self._camera(str(a.get("azione", "")).lower().strip(), str(a.get("domanda", "")))
        if name == "ricorda":
            return await asyncio.to_thread(memory.remember, a.get("categoria", ""), a.get("titolo", ""), a.get("testo", ""))
        if name == "cerca_memoria":
            return await asyncio.to_thread(memory.search, a.get("query", ""))
        if name == "dimentica":
            res = await asyncio.to_thread(memory.forget, a.get("categoria", ""), a.get("titolo", ""), self.by)
            await hub.report(res)
            return res
        if name == "attiva_scena":
            return await hub.run_scene(str(a.get("nome", "")), self.by)
        if name == "salva_scena":
            res = await asyncio.to_thread(house.save_scene, a.get("nome", ""), a.get("frasi", ""), a.get("azioni", ""), self.by)
            await hub.report(res)
            return res
        if name == "cerca_web":
            return await asyncio.to_thread(web_search.search, redact(str(a.get("query", "")))[:200])
        if name == "approfondisci":
            return await asyncio.to_thread(deep.ask, str(a.get("domanda", "")), str(a.get("contesto", "")))
        if name == "dormi":
            self.on_sleep()
            return {"status": "ok"}
        return {"status": "denied", "detail": "strumento sconosciuto"}

    async def run(self, name: str, args: dict | None) -> dict:
        """Il modello chiama uno strumento. Un errore qui non deve mai chiudere la sessione vocale."""
        started = time.monotonic()
        try:
            res = await self._dispatch(name, dict(args or {}))
        except Exception as e:
            log.error("strumento %s: %s", name, type(e).__name__)   # mai il messaggio: può contenere segreti
            res = {"status": "error", "detail": f"{name} non riuscito: {e}"}
        audit.timing(f"strumento_{str(name)[:30]}", time.monotonic() - started)
        return safe_result(name, res)
