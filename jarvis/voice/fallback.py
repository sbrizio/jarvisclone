# Le idee di fondo sono adattate da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (providers/engine_pipeline.py); trascrizione Groq, filtro delle frasi inventate e voce Piper vengono dal v1.
"""Motore di riserva: quando la quota Live finisce Jarvis non resta muto.

Voce -> trascrizione -> cervello -> Piper, frase per frase. A ogni turno si usa la strada migliore disponibile:
trascrizione Groq, oppure Whisper locale (caricato solo se serve); cervello jarvis.llm, oppure i comandi di
emergency.py se tutta la catena è esaurita. Per la conferma valgono le stesse regole di Live: la frase di Stefano va
nella linea del tempo, il testo di Jarvis al controllo dell'eco.
"""
import asyncio
import glob
import io
import json
import logging
import os
import re
import time
import uuid
import wave
from typing import Callable

import numpy as np
import requests

from jarvis import audit, events, llm, settings
from jarvis.policy.redact import redact
from jarvis.voice import emergency, prompt, usage
from jarvis.voice.engine import Event, Sink
from jarvis.voice.live import OUT_RATE, SLICE, TOOL_TIMEOUT
from jarvis.web import hub

log = logging.getLogger("jarvis.riserva")
IN_RATE = 16000
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
HALLUCINATIONS = ("sottotitoli", "amara.org", "grazie per la visione", "iscriviti al canale")
PREROLL = int(0.5 * IN_RATE) * 2        # l'audio subito prima dell'inizio frase
MAX_PHRASE = 15 * IN_RATE * 2
MIN_PHRASE = int(0.2 * IN_RATE) * 2
MAX_STEPS = 6
MAX_RESULT = 2500
SAY_LIMIT = 450
ANNOUNCE = "Il cervello principale è a riposo: uso quello di riserva."
ANNOUNCE_EMERGENCY = "Anche il cervello di riserva è a riposo. Capisco solo comandi semplici."


def groq_stt(pcm: bytes) -> str:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(IN_RATE)
        w.writeframes(pcm)
    r = requests.post(GROQ_URL, headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
                      files={"file": ("frase.wav", buf.getvalue(), "audio/wav")},
                      data={"model": GROQ_MODEL, "language": "it", "temperature": "0", "response_format": "json",
                            "prompt": ", ".join(settings.get().config["voice"]["vocabolario"])}, timeout=10)
    r.raise_for_status()
    return r.json().get("text") or ""


class LocalWhisper:
    """Si carica alla prima frase che serve: small pesa quasi 2 GB di RAM su una VM da 6 (tiny, per il percorso
    veloce, circa 100 MB). hint: parole da suggerire, aiuta molto tiny sui comandi."""

    def __init__(self, size: str = "small", hint: str | None = None) -> None:
        self._model = None
        self.size, self.hint = size, hint

    def load(self) -> None:
        if self._model is None:
            from faster_whisper import WhisperModel
            root = settings.get().root / "models" / "whisper"
            path = glob.glob(str(root / f"models--Systran--faster-whisper-{self.size}" / "snapshots" / "*"))[0]
            self._model = WhisperModel(path, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=True)

    def __call__(self, pcm: bytes) -> str:
        self.load()
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _ = self._model.transcribe(audio, language="it", beam_size=1, condition_on_previous_text=False,
                                             without_timestamps=True, initial_prompt=self.hint, max_new_tokens=120)
        return " ".join(s.text.strip() for s in segments)


class Piper:
    def __init__(self) -> None:
        self._voice = None

    def __call__(self, text: str) -> bytes:
        if self._voice is None:
            from piper import PiperVoice
            self._voice = PiperVoice.load(str(settings.get().root / "voices" / "it_IT-paola-medium.onnx"))
        chunks = list(self._voice.synthesize(text))
        x = np.frombuffer(b"".join(c.audio_int16_bytes for c in chunks), dtype=np.int16).astype(np.float32)
        n = int(x.size * OUT_RATE / chunks[0].sample_rate)
        return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.int16).tobytes()


def openai_tools(declarations: list[dict]) -> list[dict]:
    def lower(v):
        if isinstance(v, dict):
            return {k: (x.lower() if k == "type" else lower(x)) for k, x in v.items()}
        return [lower(x) for x in v] if isinstance(v, list) else v
    return [{"type": "function", "function": lower(d)} for d in declarations]


def clean_stt(text: str) -> str:
    """Whisper sul rumore inventa sottotitoli, o ripete il vocabolario che gli abbiamo suggerito.

    L'eco del vocabolario è un elenco di almeno tre voci: una parola sola può essere vera, a cominciare da "confermo".
    """
    t = (text or "").strip()
    vocab = ", ".join(settings.get().config["voice"]["vocabolario"]).lower()
    echo = t.count(",") >= 2 and t.strip(" .").lower() in vocab
    return "" if echo or any(h in t.lower() for h in HALLUCINATIONS) else t


def speakable(text: str) -> str:
    t = re.sub(r"<think>.*?(</think>|$)", " ", text or "", flags=re.S)
    t = " ".join(re.sub(r"[*#`_>|]", " ", t).split())
    return t if len(t) <= SAY_LIMIT else t[:SAY_LIMIT - 30].rsplit(" ", 1)[0] + "... il resto è in dashboard."


class ReserveEngine:
    def __init__(self, *, tools, timeline, confirmer, sink: Sink, stt: Callable = groq_stt, local_stt: Callable | None = None,
                 chat: Callable = llm.chat, tts: Callable | None = None, tool_timeout: float = TOOL_TIMEOUT) -> None:
        self.tools, self.timeline, self.confirmer, self.sink = tools, timeline, confirmer, sink
        self.stt, self.local_stt, self.chat = stt, local_stt or LocalWhisper(), chat
        self.tts, self.tool_timeout = tts or Piper(), tool_timeout
        self._stop = asyncio.Event()
        self._turns: asyncio.Queue = asyncio.Queue()
        self._ring = bytearray()
        self._recording = False
        self._cut = False
        self._busy = False
        self._stt_until = 0.0
        self._told_emergency = False
        self.announced = False                  # si dice una volta sola, non a ogni risveglio
        self._history: list[dict] = []
        self.max_history = int(settings.get().llm.get("max_history", 8)) * 2

    @property
    def idle(self) -> bool:
        return not self._busy and self._turns.empty()

    # ---------------- verso il motore ----------------

    async def send_audio(self, pcm: bytes) -> None:
        if self.timeline.jarvis_speaking():
            return                          # barge_in spento, come su Live
        self._ring.extend(pcm)
        limit = MAX_PHRASE if self._recording else PREROLL
        del self._ring[:-limit]

    def speech(self, kind: str) -> None:
        if kind == "start":
            self._recording = True
        elif self._recording:
            self._recording = False
            pcm, self._ring = bytes(self._ring), bytearray()
            if len(pcm) >= MIN_PHRASE:      # il microfono era chiuso: su un frammento Whisper inventa
                self._turns.put_nowait(("voice", pcm, self.timeline.utterances[-1]))

    async def send_text(self, text: str) -> None:
        self._turns.put_nowait(("text", text, None))

    async def audio_end(self) -> None:
        pass                                # la fine della frase la dà speech("end")

    def interrupt(self) -> None:
        if self.timeline.jarvis_speaking():
            self._cut = True
            self.timeline.jarvis_interrupted()

    def stop(self) -> None:
        self._cut = True
        self._stop.set()

    # ---------------- un turno ----------------

    async def _transcribe(self, pcm: bytes) -> str:
        if time.time() >= self._stt_until:
            try:
                return clean_stt(await asyncio.to_thread(self.stt, pcm))
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else 0
                self._stt_until = time.time() + (600 if code == 429 else 21600 if code in (401, 403, 404) else 60)
            except Exception as e:
                self._stt_until = time.time() + 60
                log.warning("trascrizione Groq: %s", type(e).__name__)
        return clean_stt(await asyncio.to_thread(self.local_stt, pcm))

    async def _run_tool(self, call: dict, msgs: list[dict]) -> None:
        fn = call.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        name = fn.get("name", "")
        try:
            res = await asyncio.wait_for(self.tools.run(name, args if isinstance(args, dict) else {}), self.tool_timeout)
        except asyncio.TimeoutError:
            res = {"status": "error", "detail": "Tempo scaduto: l'operazione potrebbe essere ancora in corso."}
        msgs.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                     "content": json.dumps(res, ensure_ascii=False)[:MAX_RESULT]})

    async def _brain(self, text: str) -> str:
        msgs = [{"role": "system", "content": prompt.build()}, *self._history, {"role": "user", "content": text}]
        tools = openai_tools(self.tools.declarations)
        reply = "Ho fatto troppi passaggi senza arrivare a una risposta."
        for _ in range(MAX_STEPS):
            _, msg, _ = await asyncio.to_thread(self.chat, msgs, tools, 900)
            calls = msg.get("tool_calls") or []
            if not calls:
                reply = (msg.get("content") or "").strip() or "Fatto."
                break
            for c in calls:
                c["id"] = uuid.uuid4().hex[:9]      # id compatibili con tutti i servizi
            msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                await self._run_tool(c, msgs)
        self._history = (self._history + [{"role": "user", "content": text},
                                          {"role": "assistant", "content": reply}])[-self.max_history:]
        return reply

    async def _think(self, text: str) -> str:
        try:
            reply = await self._brain(text)
            self._told_emergency = False
            return reply
        except RuntimeError as e:               # llm.chat: nessun servizio risponde
            log.warning("cervello di riserva: %s", type(e).__name__)
            if not self._told_emergency:
                self._told_emergency = True
                await self._say(ANNOUNCE_EMERGENCY)
            return await asyncio.to_thread(emergency.answer, text)

    async def _say(self, text: str) -> None:
        said = redact(speakable(text))
        if not said:
            return
        audit.transcript("jarvis", said)
        await self.sink(Event("said", said))
        self._cut = False
        if self.confirmer.jarvis_text(said):
            await events.publish(events.ev("error", "La parola di conferma è nella voce di Jarvis: attese annullate"))
            await hub.push_pending()
        self.confirmer.jarvis_turn_end()
        for sentence in re.findall(r"[^.!?]+[.!?]*", said):
            if self._cut:
                return
            pcm = await asyncio.to_thread(self.tts, sentence.strip())
            self.timeline.jarvis_audio(len(pcm) / 2 / OUT_RATE)
            for i in range(0, len(pcm), SLICE):
                await self.sink(Event("audio", pcm[i:i + SLICE]))

    async def _turn(self, kind: str, payload, utterance) -> None:
        if kind == "text":
            await self._say(await self._think(payload))
            return
        text = await self._transcribe(payload)
        if not text or self._stop.is_set():
            return
        utterance.parts.append(text)            # la frase giusta anche se la trascrizione ha impiegato secondi
        heard = redact(text)
        audit.transcript("stefano", heard)
        await self.sink(Event("heard", heard))
        await self._say(await self._think(text))

    async def run(self) -> str:
        self._stop.clear()
        started, err = time.monotonic(), None
        stop = asyncio.create_task(self._stop.wait())
        try:
            await self.sink(Event("connected", {"model": "riserva", "resumed": False}))
            if not self.announced:
                self.announced = True
                await self._say(ANNOUNCE)
            while not self._stop.is_set():
                get = asyncio.create_task(self._turns.get())
                await asyncio.wait({get, stop}, return_when=asyncio.FIRST_COMPLETED)
                if not get.done():
                    get.cancel()
                    break
                self._busy = True
                try:
                    await self._turn(*get.result())
                finally:
                    self._busy = False
        except Exception as e:
            err = e
            log.error("motore di riserva: %s", type(e).__name__)
        finally:
            stop.cancel()
            usage.record("riserva", time.monotonic() - started, err)
        return "stop"
