"""La regola del "confermo" a voce. Decide il codice, leggendo la linea del tempo: mai il modello.

conferma_vocale(codice) conferma sul canale "voice" SOLO se:
  1. c'è UNA sola azione in attesa e il codice è il suo (con due o più: "ambiguous", si chiede quale annullare);
  2. una frase di Stefano inizia DOPO l'ultimo cambiamento dell'elenco delle attese (così un "confermo" detto quando
     le attese erano due non vale per quella rimasta dopo un annullamento);
  3. quella frase non inizia mentre Jarvis parla, né entro `margin` secondi (0,5) dalla fine del suo audio, e inizia
     dopo che Jarvis ha parlato dall'ultimo cambiamento (ha letto l'azione, o per la seconda conferma l'ha ripetuta);
  4. la frase contiene "confermo" e nessun rifiuto (policy/phrases.py);
  5. se la frase non è ancora trascritta si aspetta al massimo `late_wait` secondi (1,5), poi "not_confirmed".
Le azioni high chiedono due conferme: la prima cambia l'elenco (policy/confirmations.py), quindi la seconda vale solo
per una frase nuova, detta dopo che Jarvis ha ripetuto l'azione. Una frase sola non conferma mai due volte.

Eco: se "confermo" compare nella trascrizione di JARVIS (output_transcription), il rischio di eco è reale: tutte le
attese vengono annullate e il registro scrive ECHO_CONFERMO.

annulla_azione(codice): annulla quella sola azione e non conferma mai niente (annullare è sempre sicuro).
"""
import asyncio
import time
from typing import Awaitable, Callable

from jarvis import audit
from jarvis.policy import confirmations, phrases
from jarvis.voice.timeline import Timeline
from jarvis.voice.transcript import TurnText

MARGIN = 0.5
LATE_WAIT = 1.5
POLL = 0.1

# motivi per cui una conferma non passa, dal più al meno informativo (finisce nel registro, mai il testo)
_REASONS = ("rifiuto", "durante_jarvis", "prima_di_jarvis", "parola_simile", "nessun_confermo", "nessuna_trascrizione",
            "nessuna_frase")


class VoiceConfirmer:
    def __init__(self, timeline: Timeline, *, margin: float = MARGIN, late_wait: float = LATE_WAIT,
                 clock: Callable[[], float] | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, by: str = "voce") -> None:
        self.timeline = timeline
        self.margin = margin
        self.late_wait = late_wait
        self.clock = clock or timeline.clock or time.time
        self.sleep = sleep
        self.by = by
        self._jarvis_turn = TurnText()
        self._echo_fired = False

    # ---------------- conferma ----------------

    def _decide(self, codice: str) -> tuple[bool, dict, str]:
        """(definitivo, risultato, motivo). Non definitivo = vale la pena aspettare la trascrizione."""
        items = confirmations.list_pending()
        cid = (codice or "").strip().lower()
        if not items:
            return True, {"status": "expired", "confirm_id": cid}, ""
        if len(items) > 1:
            return True, {
                "status": "ambiguous", "confirm_id": cid,
                "items": [{"confirm_id": i["confirm_id"], "entity": i["entity"], "action": i["action"]}
                          for i in items],
                "detail": (f"Ci sono {len(items)} azioni in attesa: a voce non si conferma niente. "
                           "Elencale in breve e chiedi a Stefano quale annullare."),
            }, ""
        p = items[0]
        if cid != p["confirm_id"]:
            return True, {"status": "not_confirmed", "confirm_id": cid,
                          "detail": "Il codice non corrisponde all'azione in attesa."}, "codice"
        since = confirmations.last_change()
        found = set()
        for u in reversed(self.timeline.utterances_since(since)):
            text = u.text
            if not text:
                found.add("nessuna_trascrizione")   # il VAD ha sentito una frase, la trascrizione non è arrivata
                continue
            if self.timeline.blocked_by_jarvis(u.start, self.margin):
                if phrases.YES.search(text):
                    found.add("durante_jarvis")
                continue
            if not self.timeline.jarvis_spoke_between(since, u.start):
                if phrases.YES.search(text):
                    found.add("prima_di_jarvis")
                continue
            if phrases.is_confirmation(text):
                return True, {"status": "confirm", "confirm_id": p["confirm_id"]}, ""
            if phrases.is_refusal(text):
                return True, {"status": "not_confirmed", "confirm_id": cid,
                              "detail": "Stefano ha detto di no: chiedi se vuole annullare."}, "rifiuto"
            found.add("parola_simile" if phrases.is_near_miss(text) else "nessun_confermo")
        reason = next((r for r in _REASONS if r in found), "nessuna_frase")
        return False, {"status": "not_confirmed", "confirm_id": cid,
                       "detail": "Stefano non ha detto 'confermo' dopo la tua domanda."}, reason

    async def confirm(self, codice: str) -> dict:
        """Strumento conferma_vocale. Aspetta al massimo late_wait secondi una trascrizione in ritardo."""
        started = self.clock()
        while True:
            final, res, reason = self._decide(codice)
            if final or self.clock() - started >= self.late_wait:
                break
            await self.sleep(POLL)
        if res["status"] == "confirm":
            # L'azione può durare (SSH fino a 60 s): in un thread, per non fermare l'audio.
            return await asyncio.to_thread(confirmations.confirm, res["confirm_id"], "voice", self.by)
        if res["status"] in ("not_confirmed", "ambiguous"):
            p = confirmations.get(res.get("confirm_id", "")) or {}
            status = "VOICE_AMBIGUOUS" if res["status"] == "ambiguous" else "VOICE_NOT_CONFIRMED"
            audit.log(p.get("entity", f"codice_{res.get('confirm_id', '')}"), p.get("action", "confirm"),
                      f"{self.by}:{reason}" if reason else self.by, status)
        return res

    # ---------------- annullamento ----------------

    def cancel(self, codice: str) -> dict:
        """Strumento annulla_azione: annulla quella sola azione. Non conferma mai niente."""
        return confirmations.reject((codice or "").strip().lower(), self.by)

    # ---------------- eco nella voce di Jarvis ----------------

    def jarvis_text(self, chunk: str | None) -> list[dict]:
        """Un pezzo di output_transcription. Se Jarvis ha detto "confermo", annulla tutte le attese."""
        self._jarvis_turn.add(chunk)
        if self._echo_fired or not phrases.YES.search(self._jarvis_turn.raw):
            return []
        self._echo_fired = True
        cancelled = []
        for p in confirmations.list_pending():
            res = confirmations.reject(p["confirm_id"], "sistema-eco")
            if res.get("status") == "rejected":
                audit.log(p["entity"], p["action"], "sistema", "ECHO_CONFERMO")
                cancelled.append(res)
        if not cancelled:
            audit.log("voce", "output_transcription", "sistema", "ECHO_CONFERMO")
        return cancelled

    def jarvis_turn_end(self) -> None:
        """Fine del turno di Jarvis: il testo accumulato riparte da zero."""
        self._jarvis_turn.reset()
        self._echo_fired = False
