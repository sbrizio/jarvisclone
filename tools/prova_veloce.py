"""Prova vera del percorso veloce contro Live (fuori da pytest): tempi fine frase -> primo audio di risposta.

Frasi sintetizzate da Piper e mandate al microfono in tempo reale; rilevatore di voce, Whisper locale, Home Assistant
(solo letture) e Gemini Live sono quelli veri. Stato e registri in un JARVIS_ROOT temporaneo: i minuti della dashboard
vera non cambiano. Serve l'ambiente del servizio (HA_TOKEN, GEMINI_API_KEY), quindi si lancia così:
  systemd-run --wait --pipe -q --uid=jarvis -p WorkingDirectory=/opt/jarvis-v2 \\
      -p EnvironmentFile=/opt/jarvis-v2/.env venv/bin/python tools/prova_veloce.py
"""
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="prova-veloce-"))
for d in ("state", "logs"):
    (TMP / d).mkdir()
shutil.copytree(REPO / "config", TMP / "config")
for d in ("models", "voices"):
    (TMP / d).symlink_to(REPO / d)
os.environ["JARVIS_ROOT"] = str(TMP)
sys.path.insert(0, str(REPO))

from jarvis import events  # noqa: E402
from jarvis.voice.fallback import Piper  # noqa: E402
from jarvis.voice.session import VoiceSession  # noqa: E402

CHUNK = 1600 * 2            # 100 ms
LIVE_IDLE = 25.0

FAST = ["Che ore sono?", "Che tempo fa?", "La luce del soggiorno è accesa?", "Che tempo fa domani?"]
LIVE = ["Dimmi in una frase che cosa sai fare.", "E qual è la capitale della Francia?"]


class MicWS:
    def __init__(self):
        self.q, self.first_audio = asyncio.Queue(), []

    async def receive(self):
        return await self.q.get()

    async def send_json(self, m):
        pass

    async def send_bytes(self, b):
        self.first_audio.append(time.time())


def to16k(pcm24: bytes) -> bytes:
    x = np.frombuffer(pcm24, dtype=np.int16).astype(np.float32)
    n = int(x.size * 16000 / 24000)
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.int16).tobytes()


async def say(ws, pcm: bytes, silence: float = 1.2) -> None:
    pcm = bytes(int(0.3 * 32000)) + pcm + bytes(int(silence * 32000))
    for i in range(0, len(pcm), CHUNK):
        ws.q.put_nowait({"type": "websocket.receive", "bytes": pcm[i:i + CHUNK]})
        await asyncio.sleep(0.1)


async def quiet(ws, seconds: float) -> None:
    await say(ws, b"", seconds)


async def main():
    piper = Piper()
    voices = {t: to16k(piper(t)) for t in FAST + LIVE}
    ws = MicWS()
    s = VoiceSession(ws)
    seen = []

    async def on_bus(m):
        if m.get("type") in ("heard", "say", "voice"):
            seen.append(f"{time.strftime('%H:%M:%S')} {m['type']}: {m.get('text') or m.get('engine')}")
    events.subscribe(on_bus)
    run = asyncio.create_task(s.run())
    while s._warm is None or not s._warm.done():   # Whisper e Piper scaldati, come dopo un po' che il browser è collegato
        await asyncio.sleep(0.2)
    ws.q.put_nowait({"type": "websocket.receive", "text": '{"type":"wake"}'})
    await asyncio.sleep(0.5)

    for t in FAST:
        await say(ws, voices[t])
        await quiet(ws, 9)                          # Jarvis finisce di parlare: sopra la sua voce non si sente
    print("Live aperto durante i comandi veloci:", bool(s.connected))

    await say(ws, voices[LIVE[0]])
    await quiet(ws, 8)
    print("Live aperto dopo la domanda libera:", s.connected)
    await say(ws, voices[LIVE[1]])
    await quiet(ws, 8)
    t0 = time.time()
    while s.connected and time.time() - t0 < LIVE_IDLE + 15:
        await quiet(ws, 1)
    print(f"Live chiuso da solo: {not s.connected}, dopo {time.time() - t0:.0f} s dall'ultima risposta (circa)")
    await say(ws, voices[FAST[0]])
    await quiet(ws, 4)

    ws.q.put_nowait({"type": "websocket.disconnect"})
    await asyncio.wait_for(run, 30)
    print("\n".join(seen))
    for line in (TMP / "logs" / "actions.log").read_text().splitlines():
        if "TIMING" in line:
            print("  ", line)
    print((TMP / "state" / "voice_usage.jsonl").read_text())
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
