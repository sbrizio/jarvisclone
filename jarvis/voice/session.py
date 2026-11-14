"""Una conversazione a voce: un browser collegato a /audio, un microfono alla volta.

Addormentato: l'audio va solo alla wake word e non esce dalla VM. Sveglio, con il percorso veloce (voice.veloce):
ogni frase la trascrive Whisper locale e, se è un comando noto (fast.py), la esegue il codice e risponde Piper;
altrimenti si apre Gemini e la frase gli arriva com'era. Senza percorso veloce Gemini si apre al risveglio.
Live si chiude dopo voice.live_chiudi_dopo_s secondi senza attività e riceve audio solo mentre Stefano parla.
Il motore resta lo stesso tra un'apertura e l'altra, così il codice di ripresa conserva il filo.
"""
import asyncio
import json
import logging
import time

import numpy as np

from jarvis import audit, events, settings
from jarvis.brain import conversation, recap
from jarvis.policy import confirmations
from jarvis.policy.redact import redact
from jarvis.policy.untrusted import untrusted
from jarvis.voice.confirm import VoiceConfirmer
from jarvis.voice.echo import EchoGuard, pcm_level
from jarvis.voice.engine import Event
from jarvis.voice import fast, usage
from jarvis.voice.fallback import MAX_PHRASE, MIN_PHRASE, PREROLL, LocalWhisper, ReserveEngine, clean_stt
from jarvis.voice.live import LiveEngine
from jarvis.voice.live_models import LiveLadder
from jarvis.voice.timeline import Timeline
from jarvis.voice.tools import ToolBox
from jarvis.voice.vad import SpeechDetector
from jarvis.voice.wake import WakeWord

log = logging.getLogger("jarvis.voice")
SLEEP_AFTER = 120.0     # secondi senza che Stefano parli prima di tornare a dormire
ECHO_TAIL = 0.25        # dopo la fine di Jarvis: passa solo una voce diversa dalla sua
MAX_CHUNK = 64 * 1024
MAX_BUFFER = MAX_PHRASE  # la frase detta mentre Gemini si collega non si perde
LIVE_IDLE = 25.0        # secondi senza attività prima di chiudere Live (voice.live_chiudi_dopo_s)
IN_RATE, OUT_RATE = 16000, 24000


def default_vad() -> SpeechDetector:
    return SpeechDetector(str(settings.get().root / "models" / "openwakeword" / "silero_vad.onnx"))


def default_wake(on_detect) -> WakeWord:
    return WakeWord(on_detect, settings.get().root / "models" / "openwakeword")


def default_engine(s: "VoiceSession") -> LiveEngine:
    return LiveEngine(ladder=LiveLadder(), tools=s.tools, timeline=s.timeline, confirmer=s.confirmer, sink=s.on_engine)


def default_reserve(s: "VoiceSession") -> ReserveEngine:
    return ReserveEngine(tools=s.tools, timeline=s.timeline, confirmer=s.confirmer, sink=s.on_engine)


def default_fast_stt() -> LocalWhisper | None:
    if not fast.enabled():
        return None
    return LocalWhisper(str(settings.get().config["voice"]["veloce"].get("whisper", "tiny")), fast.hint())


class VoiceSession:
    def __init__(self, ws, make_engine=default_engine, make_vad=default_vad, make_wake=default_wake,
                 make_reserve=default_reserve, make_fast_stt=default_fast_stt, sleep_after: float = SLEEP_AFTER,
                 tick: float = 1.0, live_idle: float | None = None) -> None:
        self.ws = ws
        self.timeline = Timeline()
        self.confirmer = VoiceConfirmer(self.timeline)
        self.tools = ToolBox(self.confirmer, on_sleep=self._sleep_soon)
        self.echo = EchoGuard()
        self.make_vad, self.make_wake = make_vad, make_wake
        self.live = self.engine = make_engine(self)
        self.reserve = make_reserve(self)
        self.sleep_after, self.tick = sleep_after, tick
        self.live_idle = float(settings.get().config["voice"].get("live_chiudi_dopo_s", LIVE_IDLE)
                               if live_idle is None else live_idle)     # 0: Live resta aperto finché si è svegli
        self.fast_stt = make_fast_stt()
        self._ring = bytearray()                   # l'audio appena prima dell'inizio di una frase
        self._phrase: bytearray | None = None      # la frase in corso, quando Live è chiuso
        self._fast_lock = asyncio.Lock()
        self._fast_tasks: set[asyncio.Task] = set()
        self._fast_speaking = False
        self._opening = False                      # Live aperto da una frase: il primo audio si misura a parte
        self._warm: asyncio.Task | None = None
        self.awake = False
        self.connected = False
        self.last_voice = time.time()
        self._talk: asyncio.Task | None = None
        self._buffer = bytearray()
        self._play_at = 0.0
        self._phrase_end: float | None = None      # fine dell'ultima frase, finché non arriva il primo audio
        self._said: list[tuple[str, str]] = []     # frasi della sessione, per il riassunto di fine sessione
        self._recap: asyncio.Task | None = None

    async def _send(self, msg: dict) -> None:
        try:
            await self.ws.send_json(msg)
        except Exception as e:
            log.warning("browser non raggiungibile: %s", type(e).__name__)

    # ---------------- sveglia e sonno ----------------

    async def wake_up(self) -> None:
        if self.awake:
            return
        if self._talk:
            await self._talk               # il motore di prima deve aver finito
        self.awake, self.connected = True, False
        self.last_voice = time.time()
        self._buffer.clear()
        self._phrase = None
        self._said = []
        await self._send({"type": "state", "awake": True})
        await events.publish({"type": "voice_state", "awake": True})
        if self.fast_stt is None:
            self._talk = asyncio.create_task(self._converse())
        else:
            await self._fast_ready()

    async def _fast_ready(self) -> None:
        await events.publish({"type": "voice", "engine": "veloce", "model": f"whisper-{self.fast_stt.size}",
                              "paused": self.live.ladder.paused()})
        await events.publish(events.ev("result", "Ti ascolto"))

    def _engine_on(self) -> bool:
        return self._talk is not None and not self._talk.done()

    async def _converse(self) -> None:
        if not self.awake:      # a dormire o scollegato prima di partire: il motore resterebbe su Gemini senza nessuno
            return
        while self.awake:
            self.engine = self.live
            reason = await self.live.run()
            self.connected = False
            if reason == "stop":
                if self.awake and self._buffer:
                    continue                # una frase arrivata mentre Live si chiudeva
                if self.awake and self.fast_stt is not None:
                    await self._fast_ready()
                return
            if reason != "quota":
                await events.publish(events.ev("error", "Chiave Gemini non valida: torno a dormire"))
                await self.sleep()
                return
            await self._on_reserve()

    def _live_is_back(self) -> bool:
        return (self.live.ladder.pick() is not None and self.reserve.idle and not self.vad.speaking
                and not self.timeline.jarvis_speaking())

    async def _on_reserve(self) -> None:
        """Quota Live finita: riserva, e ritorno a Live appena torna, mai a metà di una frase."""
        self.engine = self.reserve
        run = asyncio.create_task(self.reserve.run())
        while self.awake and not run.done() and not self._live_is_back():
            await asyncio.sleep(self.tick)
        self.reserve.stop()
        await run
        self.connected = False

    async def sleep(self) -> None:
        if not self.awake:
            return
        self.awake = self.connected = False
        self._phrase = None
        self.engine.stop()
        await self._send({"type": "state", "awake": False})
        await events.publish({"type": "voice_state", "awake": False})
        await events.publish(events.ev("result", "In attesa di 'Hey Jarvis'"))
        self._save_recap()

    def _save_recap(self) -> None:
        """Fine sessione: in un thread, così la sveglia successiva non aspetta il servizio LLM."""
        lines, self._said = self._said, []
        if lines:
            self._recap = asyncio.get_running_loop().create_task(asyncio.to_thread(recap.save, lines))

    def _sleep_soon(self) -> None:
        # Strumento dormi: un attimo dopo, per lasciare al modello il tempo di salutare.
        loop = asyncio.get_running_loop()
        loop.call_later(1.5, lambda: loop.create_task(self.sleep()))

    async def _watch_sleep(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            quiet = time.time() - self.last_voice > self.sleep_after
            if self.awake and quiet and not self.timeline.jarvis_speaking() and not confirmations.list_pending():
                await self.sleep()
            elif self._live_is_idle():
                self.live.stop()            # Live si riapre alla prossima frase che il percorso veloce non conosce

    def _live_is_idle(self) -> bool:
        # shortcut: un esito in background (ops) che arriva a Live chiuso si vede in dashboard ma non si dice a voce;
        # se servisse, leggerlo con Piper dopo redact e untrusted.
        return (self.live_idle > 0 and self.awake and self.connected and self.engine is self.live
                and self.live.idle_for() > self.live_idle and not self.vad.speaking
                and not self.timeline.jarvis_speaking() and not confirmations.list_pending())

    # ---------------- microfono ----------------

    def _echo_blocks(self, pcm: bytes, now: float) -> bool:
        """Subito dopo Jarvis il suono è ancora nella stanza: passa solo una voce che non è la sua."""
        if self.timeline.jarvis_speaking(now):
            return False                    # lo ferma il motore (barge_in)
        if self.timeline.blocked_by_jarvis(now, ECHO_TAIL):
            samples = np.frombuffer(pcm, dtype=np.int16)
            return not self.echo.is_user_speech(samples, IN_RATE, pcm_level(samples), when=now)
        if self.echo._hist:
            self.echo.reset()
        return False

    async def mic(self, pcm: bytes) -> None:
        if len(pcm) % 2 or len(pcm) > MAX_CHUNK:
            return
        now = time.time()
        if not self.awake:
            self.wake.feed(pcm)
            return
        found = self.vad.feed(pcm, now)
        for kind, t in found:
            self.last_voice = now
            (self.timeline.speech_start if kind == "start" else self.timeline.speech_end)(at=t)
            self._phrase_end = t if kind == "end" else None
            self.engine.speech(kind)
        if self.vad.speaking:
            self.last_voice = now
        kinds = {k for k, _ in found}
        voiced = self.vad.speaking or bool(kinds)       # fuori dalle frasi l'audio non va da nessuna parte
        preroll = bytes(self._ring) if "start" in kinds else b""
        self._ring.extend(pcm)
        del self._ring[:-PREROLL]
        if self._engine_on():
            if voiced and not self.connected:
                self._buffer.extend(preroll + pcm)
                del self._buffer[:-MAX_BUFFER]
            elif voiced and not self._echo_blocks(pcm, now):
                await self.engine.send_audio(preroll + pcm)
            if "end" in kinds and self.connected:
                await self.engine.audio_end()
            return
        if "start" in kinds:        # mentre Jarvis parla, o subito dopo, è la sua eco
            start = next(t for k, t in found if k == "start")
            self._phrase = None if self.timeline.blocked_by_jarvis(start, ECHO_TAIL) else bytearray(preroll)
        if self._phrase is not None and voiced:
            self._phrase.extend(pcm)
            del self._phrase[:-MAX_PHRASE]
        if "end" in kinds and self._phrase is not None:
            phrase, self._phrase = bytes(self._phrase), None
            if len(phrase) >= MIN_PHRASE:
                self._on_phrase(phrase)

    # ---------------- percorso veloce ----------------

    def _on_phrase(self, pcm: bytes) -> None:
        if self.fast_stt is None:
            self._open_live(pcm)
            return
        task = asyncio.create_task(self._fast_turn(pcm, self.timeline.utterances[-1]))
        self._fast_tasks.add(task)
        task.add_done_callback(self._fast_tasks.discard)

    def _open_live(self, pcm: bytes) -> None:
        self._buffer.extend(pcm)
        del self._buffer[:-MAX_BUFFER]
        if not self._engine_on():
            self._opening = True
            self._talk = asyncio.create_task(self._converse())

    async def _fast_turn(self, pcm: bytes, utterance) -> None:
        async with self._fast_lock:             # una frase alla volta, nell'ordine in cui sono state dette
            if self._warm is not None:
                await self._warm
            if not self.awake:
                return
            if self.fast_stt is None:           # modelli non caricati: resta Live
                self._open_live(pcm)
                return
            started = time.monotonic()
            try:
                text = clean_stt(await asyncio.to_thread(self.fast_stt, pcm))
            except Exception as e:
                log.warning("Whisper locale: %s", type(e).__name__)
                text = None
            audit.timing("whisper_veloce", time.monotonic() - started)
            if text == "" or (text and fast.echo_of_hint(text)) or not self.awake:
                return                          # rumore: Whisper inventa, non si apre Live per niente
            plan = fast.match(text) if text else None
            if plan is None or self._engine_on():
                self._open_live(pcm)
                return
            utterance.parts.append(text)
            heard = redact(text)
            audit.transcript("stefano", heard)
            await self.on_engine(Event("heard", heard))
            reply = await fast.run(plan)
            self._fast_speaking = True
            try:
                await self.reserve._say(reply)
            finally:
                self._fast_speaking = False
            usage.record("veloce", time.monotonic() - started)

    # ---------------- dal motore ----------------

    async def on_engine(self, e: Event) -> None:
        if e.kind == "audio":
            if self._phrase_end is not None:
                what = "primo_audio_veloce" if self._fast_speaking else "primo_audio_apertura" if self._opening \
                    else "primo_audio"
                audit.timing(what, time.time() - self._phrase_end)
                self._phrase_end = None
            if not self._fast_speaking:
                self._opening = False
            samples = np.frombuffer(e.data, dtype=np.int16)
            # L'audio arriva più in fretta di quanto suona: per l'eco conta quando suonerà davvero.
            self._play_at = max(self._play_at, time.time()) + samples.size / OUT_RATE
            self.echo.note_output(samples, OUT_RATE, pcm_level(samples), when=self._play_at)
            await self.ws.send_bytes(e.data)
        elif e.kind == "heard":
            self._note("stefano", e.data)
            await events.publish(events.ev("heard", e.data))
        elif e.kind == "said":
            self._note("jarvis", e.data)
            await events.publish(events.ev("say", e.data))
        elif e.kind == "interrupted":
            self._play_at = 0.0
            await self._send({"type": "interrupted"})
        elif e.kind == "connected":
            self.connected = True
            model = e.data["model"]
            if model != "riserva":
                self.reserve.announced = False      # la prossima volta che Live finisce va detto di nuovo
            await events.publish({"type": "voice", "engine": "riserva" if model == "riserva" else "live",
                                  "model": model, "paused": self.live.ladder.paused()})
            await events.publish(events.ev("result", "Ti ascolto"))
            pending, self._buffer = bytes(self._buffer), bytearray()
            if pending and model == "riserva" and not self.vad.speaking:
                self.engine.speech("start")         # la riserva vuole la frase intera, con inizio e fine
                await self.engine.send_audio(pending)
                self.engine.speech("end")
            elif pending:
                await self.engine.send_audio(pending)
                if not self.vad.speaking:
                    await self.engine.audio_end()

    def _note(self, who: str, text) -> None:
        if not isinstance(text, str) or not text.strip():
            return
        conversation.add(who, "voce", text)
        if self._said and self._said[-1][0] == who:
            self._said[-1] = (who, f"{self._said[-1][1]} {text.strip()}")
        else:
            self._said.append((who, text.strip()))
        del self._said[:-60]

    async def _on_bus(self, msg: dict) -> None:
        """Gli esiti delle operazioni in background si riferiscono a voce: il loro testo arriva dai server."""
        if msg.get("source") == "ops" and self.connected:
            await self.engine.send_text("[ESITO] " + untrusted("server", redact(msg.get("text", ""))))

    # ---------------- browser ----------------

    async def _control(self, text: str) -> None:
        try:
            kind = json.loads(text).get("type")
        except (ValueError, AttributeError):
            return
        if kind == "wake":
            await self.wake_up()
        elif kind == "sleep":
            await self.sleep()
        elif kind == "interrupt":
            (self.engine if self._engine_on() else self.reserve).interrupt()
            self._play_at = 0.0
            await self._send({"type": "interrupted"})
        elif kind == "playback_done":
            self.timeline.playback_done()

    def _heard_wake(self) -> None:
        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self.wake_up()))

    def _load(self) -> bool:
        self.vad = self.make_vad()
        self.wake = self.make_wake(self._heard_wake)
        return self.wake.start()

    def _warm_fast(self) -> None:
        """Whisper e Piper caricati subito, ma a parte: la parola di attivazione non li aspetta (~10 s qui)."""
        try:
            self.fast_stt(bytes(16000))
            self.reserve.tts("Pronto.")
        except Exception as e:
            log.error("percorso veloce non disponibile, si usa solo Live: %s", type(e).__name__)
            self.fast_stt = None

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        if not await asyncio.to_thread(self._load):
            await events.publish(events.ev("error", "Parola di attivazione non disponibile: usa 'Parla ora'"))
        if self.fast_stt is not None:
            self._warm = asyncio.create_task(asyncio.to_thread(self._warm_fast))
        unsubscribe = events.subscribe(self._on_bus)
        watch = asyncio.create_task(self._watch_sleep())
        await self._send({"type": "state", "awake": False})
        try:
            while True:
                msg = await self.ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    return
                if msg.get("bytes"):
                    await self.mic(msg["bytes"])
                elif msg.get("text"):
                    await self._control(msg["text"])
        finally:
            unsubscribe()
            watch.cancel()
            self.engine.stop()
            self.awake = False
            for t in self._fast_tasks:
                t.cancel()
            self._save_recap()
            await events.publish({"type": "voice_state", "awake": False})
            if self._talk:
                await self._talk
            self.wake.stop()
