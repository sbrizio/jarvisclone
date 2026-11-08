"""Linea del tempo della conversazione: quando parla Jarvis e quando iniziano e finiscono le frasi di Stefano.

La trascrizione di Gemini dice COSA è stato detto, non DA QUANDO. La regola del "confermo" ha bisogno dei tempi
(una conferma vale solo se la frase di Stefano inizia dopo che Jarvis ha finito di parlare), quindi li tiene il server:

  Jarvis   dal primo audio di un turno alla fine della riproduzione. La fine è la più tarda tra la stima del server
           (audio accodato a quello già in riproduzione, più un margine di rete) e il segnale playback_done del
           browser. Un'interruzione chiude l'intervallo in quell'istante.
  Stefano  inizio e fine di ogni frase dal rilevatore di voce del server (vad.py). I pezzi di trascrizione si
           attaccano alla frase aperta, oppure all'ultima chiusa da poco (la trascrizione arriva in ritardo). Un pezzo
           senza frase ha inizio sconosciuto (start=None) e non può mai confermare.

Logica pura: niente audio, niente rete. L'orologio è iniettabile, così i test decidono i tempi.
"""
import time
from dataclasses import dataclass, field
from typing import Callable

from jarvis.voice.transcript import clean, is_repeat_chunk


@dataclass
class JarvisSpeech:
    start: float
    estimated_end: float
    playback_done: float | None = None
    cut: float | None = None  # interruzione: l'audio si è fermato qui

    @property
    def end(self) -> float:
        if self.cut is not None:
            return self.cut
        return max(self.estimated_end, self.playback_done or 0.0)


@dataclass
class Utterance:
    start: float | None          # None = inizio sconosciuto (trascrizione arrivata senza una frase rilevata)
    end: float | None = None     # None = frase ancora aperta
    parts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join("".join(self.parts).split())


class Timeline:
    def __init__(self, clock: Callable[[], float] = time.time, net_margin: float = 0.3,
                 attach_window: float = 2.0, keep_seconds: float = 300.0) -> None:
        self.clock = clock
        self.net_margin = net_margin        # ritardo stimato tra invio dell'audio e riproduzione nel browser
        self.attach_window = attach_window  # quanto dopo la fine di una frase può ancora arrivare la sua trascrizione
        self.keep_seconds = keep_seconds
        self.jarvis: list[JarvisSpeech] = []
        self.utterances: list[Utterance] = []
        self._cursor = 0.0                  # quando finirà, secondo la stima, l'audio già mandato

    def _now(self, at: float | None) -> float:
        return self.clock() if at is None else at

    # ---------------- Jarvis ----------------

    def jarvis_audio(self, seconds: float, at: float | None = None) -> JarvisSpeech:
        """Il server manda al browser `seconds` di audio di Jarvis."""
        now = self._now(at)
        cur = self.jarvis[-1] if self.jarvis else None
        if cur is None or cur.cut is not None or now > cur.end:
            cur = JarvisSpeech(start=now, estimated_end=now)
            self.jarvis.append(cur)
            self._cursor = now
        self._cursor = max(self._cursor, now) + max(0.0, seconds)
        cur.estimated_end = self._cursor + self.net_margin
        self._prune(now)
        return cur

    def playback_done(self, at: float | None = None) -> None:
        """Il browser dice che la coda di riproduzione è vuota."""
        now = self._now(at)
        for sp in reversed(self.jarvis):
            if sp.start <= now:
                sp.playback_done = max(sp.playback_done or 0.0, now)
                return

    def jarvis_interrupted(self, at: float | None = None) -> None:
        """Jarvis è stato interrotto: il browser ha svuotato la coda in questo istante."""
        now = self._now(at)
        if self.jarvis and self.jarvis[-1].start <= now < self.jarvis[-1].end:
            self.jarvis[-1].cut = now
        self._cursor = now

    def jarvis_speaking(self, at: float | None = None) -> bool:
        now = self._now(at)
        return any(sp.start <= now < sp.end for sp in self.jarvis)

    def blocked_by_jarvis(self, t: float, margin: float) -> bool:
        """True se l'istante t cade mentre Jarvis parla o entro `margin` secondi dalla fine del suo audio."""
        return any(sp.start <= t < sp.end + margin for sp in self.jarvis)

    def jarvis_spoke_between(self, since: float, t: float) -> bool:
        """True se Jarvis ha finito di parlare dopo `since` e prima di t (ha letto l'azione o l'ha ripetuta)."""
        return any(since < sp.end <= t for sp in self.jarvis)

    # ---------------- Stefano ----------------

    def _open(self) -> Utterance | None:
        u = self.utterances[-1] if self.utterances else None
        return u if u is not None and u.start is not None and u.end is None else None

    def speech_start(self, at: float | None = None) -> Utterance:
        """Il rilevatore di voce ha sentito iniziare una frase."""
        now = self._now(at)
        open_u = self._open()
        if open_u is not None:
            open_u.end = now
        u = Utterance(start=now)
        self.utterances.append(u)
        self._prune(now)
        return u

    def speech_end(self, at: float | None = None) -> None:
        open_u = self._open()
        if open_u is not None:
            open_u.end = self._now(at)

    def user_text(self, chunk: str | None, at: float | None = None) -> Utterance:
        """Arriva un pezzo di input_transcription: si attacca alla frase giusta."""
        now = self._now(at)
        c = clean(chunk)
        target = self._open()
        if target is None and self.utterances:
            last = self.utterances[-1]
            if last.start is not None and last.end is not None and now - last.end <= self.attach_window:
                target = last
        if target is None:
            target = Utterance(start=None, end=now)
            self.utterances.append(target)
        if c.strip() and not is_repeat_chunk(c, target.parts):
            target.parts.append(c)
        return target

    def utterances_since(self, t: float) -> list[Utterance]:
        """Frasi con inizio noto, iniziate da t in poi (le più recenti per ultime)."""
        return [u for u in self.utterances if u.start is not None and u.start >= t]

    def _prune(self, now: float) -> None:
        cutoff = now - self.keep_seconds
        self.jarvis = [sp for sp in self.jarvis if sp.end >= cutoff]
        self.utterances = [u for u in self.utterances if (u.end is None or u.end >= cutoff)]
