# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c (main.py, JarvisLive:
# _build_config, _receive_audio, run, _watch_stall). Modifiche: niente UI, strumenti in task a parte con timeout, la
# conferma passa solo da voice/confirm.py, a scala finita si torna alla sessione per la riserva.
"""Motore Gemini Live: la conversazione, la ripresa se cade la connessione, gli strumenti.

Regole che questo file deve tenere:
  - input_transcription va alla linea del tempo, output_transcription solo al controllo dell'eco: la conferma nasce
    SOLO dalla voce di Stefano, tramite confirm.py, mai da quello che dice o chiede il modello.
  - La ricezione non si ferma mai: ogni chiamata a strumenti gira in un task suo, con timeout. Serve anche perché la
    trascrizione del "confermo" può arrivare dopo la chiamata a conferma_vocale.
  - Niente testo né audio nei log: dei problemi si scrive solo il tipo.
"""
import asyncio
import logging
import os
import time

from google import genai
from google.genai import types

from jarvis import audit, events, settings
from jarvis.policy.redact import redact
from jarvis.voice import prompt, usage
from jarvis.voice.engine import Event, Sink
from jarvis.voice.live_models import LiveLadder
from jarvis.voice.transcript import TurnText
from jarvis.web import hub

log = logging.getLogger("jarvis.live")
OUT_RATE = 24000
SLICE = 2400          # 50 ms: un'interruzione ferma l'audio in fretta
TOOL_TIMEOUT = 90.0   # più del service-restart (60 s)
STALL_LIMIT = 30.0    # silenzio del server dopo un invio prima di ricostruire la sessione
BACKOFF_MAX = 60.0
END_SILENCE = bytes(32000)  # 1 s a 16 kHz dopo ogni frase


class Stalled(Exception):
    """Il server non risponde più a quello che gli abbiamo mandato."""


def _connect(model: str, config):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return client.aio.live.connect(model=model, config=config)


class LiveEngine:
    def __init__(self, *, ladder: LiveLadder, tools, timeline, confirmer, sink: Sink, connect=_connect,
                 tool_timeout: float = TOOL_TIMEOUT, stall_limit: float = STALL_LIMIT, backoff: float = 3.0) -> None:
        self.ladder, self.tools, self.timeline, self.confirmer = ladder, tools, timeline, confirmer
        self.sink, self.connect = sink, connect
        self.tool_timeout, self.stall_limit, self.backoff_start = tool_timeout, stall_limit, backoff
        self.cfg = settings.get().config["voice"]
        self.barge_in = bool(self.cfg.get("barge_in", False))
        self._session = None
        self._handle: str | None = None          # in RAM: domani si riparte da una conversazione nuova
        self._stop = asyncio.Event()
        self._discard = False                    # dopo un'interruzione si butta l'audio fino a fine turno
        self._deadline: float | None = None
        self._tool_tasks: set[asyncio.Task] = set()
        self._heard, self._said = TurnText(), TurnText()
        self.last_activity = time.monotonic()    # ultimo audio mandato o ultima risposta: per chiudere da fermi

    def config(self) -> types.LiveConnectConfig:
        v = self.cfg
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            input_audio_transcription=types.AudioTranscriptionConfig(language_codes=[v["lingua"]],
                                                                     custom_vocabulary=v["vocabolario"]),
            output_audio_transcription={},
            system_instruction=prompt.build(),
            tools=[{"function_declarations": self.tools.declarations}],
            session_resumption=types.SessionResumptionConfig(handle=self._handle),
            context_window_compression=types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow()),
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=v["voce"]))),
        )

    # ---------------- verso Gemini ----------------

    async def send_audio(self, pcm: bytes) -> None:
        s = self._session
        if s is None or (not self.barge_in and self.timeline.jarvis_speaking()):
            return
        self.last_activity = time.monotonic()
        try:
            await s.send_realtime_input(audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000"))
        except Exception as e:
            log.warning("audio non inviato: %s", type(e).__name__)   # la ricezione vedrà la chiusura

    async def audio_end(self) -> None:
        """Fine della frase: il microfono smette di mandare. Il solo audio_stream_end non basta (provato il 14/11:
        nessuna risposta): il rilevatore di Gemini vuole sentire il silenzio, quindi prima ne arriva un secondo."""
        if self._session is not None:
            try:
                await self._session.send_realtime_input(audio=types.Blob(data=END_SILENCE,
                                                                         mime_type="audio/pcm;rate=16000"))
                await self._session.send_realtime_input(audio_stream_end=True)
            except Exception as e:
                log.warning("fine audio non inviata: %s", type(e).__name__)

    def idle_for(self) -> float:
        """Secondi da quando Live non fa niente: 0 finché uno strumento sta lavorando."""
        return 0.0 if self._tool_tasks else time.monotonic() - self.last_activity

    async def send_text(self, text: str) -> None:
        if self._session is not None:
            await self._session.send_client_content(turns={"role": "user", "parts": [{"text": text}]},
                                                    turn_complete=True)
            self._arm()

    def speech(self, kind: str) -> None:
        pass                                # la fine del turno la decide il server

    def interrupt(self) -> None:
        if self.timeline.jarvis_speaking():
            self._discard = True
            self.timeline.jarvis_interrupted()

    def stop(self) -> None:
        self._stop.set()

    # ---------------- guardiano dei silenzi ----------------

    def _arm(self) -> None:
        if self._deadline is None:          # non si sposta: un invio dopo l'altro verso il nulla non deve azzerarlo
            self._deadline = time.monotonic() + self.stall_limit

    async def _watch_stall(self) -> None:
        while True:
            await asyncio.sleep(min(2.0, self.stall_limit / 2))
            if self._deadline is not None and time.monotonic() >= self._deadline:
                raise Stalled("nessuna risposta dal server")

    # ---------------- da Gemini ----------------

    async def _flush_text(self) -> None:
        for who, kind, turn in (("stefano", "heard", self._heard), ("jarvis", "said", self._said)):
            text = redact(turn.text)
            turn.reset()
            if text:
                audit.transcript(who, text)
                await self.sink(Event(kind, text))

    async def _jarvis_said(self, text: str) -> None:
        self._said.add(text)
        if self.confirmer.jarvis_text(text):
            await events.publish(events.ev("error", "La parola di conferma è nella voce di Jarvis: attese annullate"))
            await hub.push_pending()

    async def _content(self, sc) -> None:
        if sc.input_transcription and sc.input_transcription.text:
            self.timeline.user_text(sc.input_transcription.text)
            self._heard.add(sc.input_transcription.text)
        if sc.output_transcription and sc.output_transcription.text:
            await self._jarvis_said(sc.output_transcription.text)
        if sc.interrupted:
            self.timeline.jarvis_interrupted()
            await self.sink(Event("interrupted"))
        if sc.turn_complete:
            self.confirmer.jarvis_turn_end()
            self._discard = False
            await self._flush_text()

    async def _message(self, s, r) -> None:
        self._deadline = None               # qualunque cosa arrivi dimostra che il server è vivo
        if r.data or r.server_content or r.tool_call:
            self.last_activity = time.monotonic()
        up = r.session_resumption_update
        if up is not None and up.resumable and up.new_handle:   # a metà turno il codice non è riutilizzabile
            self._handle = up.new_handle
        if r.data and not self._discard:
            self.timeline.jarvis_audio(len(r.data) / 2 / OUT_RATE)
            for i in range(0, len(r.data), SLICE):
                await self.sink(Event("audio", r.data[i:i + SLICE]))
        if r.server_content:
            await self._content(r.server_content)
        if r.tool_call:
            task = asyncio.create_task(self._tools(s, r.tool_call.function_calls))
            self._tool_tasks.add(task)
            task.add_done_callback(self._tool_tasks.discard)

    async def _one_tool(self, fc) -> types.FunctionResponse:
        try:
            res = await asyncio.wait_for(self.tools.run(fc.name, dict(fc.args or {})), self.tool_timeout)
        except asyncio.TimeoutError:
            res = {"status": "error", "detail": "Tempo scaduto: l'operazione potrebbe essere ancora in corso."}
        return types.FunctionResponse(id=fc.id, name=fc.name, response={"result": res})

    async def _tools(self, s, calls) -> None:
        # shortcut: se la connessione cade adesso il risultato si perde (il modello non lo vede), l'azione no: resta nel registro; va ripreso quando sapremo quanto è frequente.
        try:
            out = [await self._one_tool(fc) for fc in calls]
            await s.send_tool_response(function_responses=out)
            self._arm()
            if self.tools.image:
                img, question = self.tools.image
                self.tools.image = None
                await s.send_client_content(turns=types.Content(role="user", parts=[
                    types.Part.from_bytes(data=img, mime_type="image/jpeg"),
                    types.Part(text=f"[Immagine dalla telecamera] {question}")]), turn_complete=True)
        except Exception as e:
            log.warning("risposta allo strumento non inviata: %s", type(e).__name__)

    async def _receive(self, s) -> None:
        while True:
            got = False
            async for r in s.receive():
                got = True
                await self._message(s, r)
            if not got:
                raise ConnectionError("sessione chiusa dal server")

    async def _serve(self, s) -> None:
        tasks = {asyncio.create_task(c) for c in (self._receive(s), self._watch_stall(), self._stop.wait())}
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending | self._tool_tasks:
            t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for t in done:
            if t.exception():
                raise t.exception()

    # ---------------- la sessione e la sua ripresa ----------------

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    async def run(self) -> str:
        backoff = self.backoff_start
        self._stop.clear()                  # lo stesso motore riparte a ogni risveglio e tiene il codice di ripresa
        while not self._stop.is_set():
            model = self.ladder.pick()
            if model is None:
                return "quota"
            resumed, started, err = self._handle is not None, time.monotonic(), None
            try:
                async with self.connect(model, self.config()) as s:
                    self._session, self._deadline, self.last_activity = s, None, time.monotonic()
                    audit.timing("live_calda" if resumed else "live_fredda", time.monotonic() - started)
                    await self.sink(Event("connected", {"model": model, "resumed": resumed}))
                    backoff = self.backoff_start
                    await self._serve(s)
            except Exception as e:
                err = e
            finally:
                self._session = None
                self._discard = False
                await self._flush_text()
                usage.record(model, time.monotonic() - started, err)
            if err is None:
                continue
            text = str(err)
            log.warning("sessione Live finita: %s", type(err).__name__)
            if resumed and any(w in text.lower() for w in ("resum", "handle", "invalid_argument", "not_found")):
                self._handle = None     # un codice rifiutato si butta, o bloccherebbe ogni riconnessione
            elif self.ladder.note_failure(model, err):
                pass                    # gradino dopo, subito
            elif "api key" in text.lower():
                return "chiave"
            else:
                await self._wait(backoff)
                backoff = min(backoff * 2, BACKOFF_MAX)
        return "stop"
