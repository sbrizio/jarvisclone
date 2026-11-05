"""Prova vera del motore Live (fase 1, punto 7): una connessione, due turni, al massimo 3 richieste.

Usa jarvis/voice/live.py con gli strumenti veri: il comando è una lettura (status su pve, via agente).
Le domande sono audio Piper in tempo reale. Va lanciato come utente jarvis, perché scrive i registri del servizio:
  runuser -u jarvis -- env JARVIS_ROOT=/opt/jarvis-v2 HOME=/tmp venv/bin/python -I -B tools/prova_motore.py <cartella>
La chiave la carica il codice dal .env (solo GEMINI_API_KEY) e non viene mai stampata.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

import numpy as np  # noqa: E402
from piper import PiperVoice, SynthesisConfig  # noqa: E402

import prova_live as pl  # noqa: E402
import prova_voci as pv  # noqa: E402
from jarvis.voice.confirm import VoiceConfirmer  # noqa: E402
from jarvis.voice.live import LiveEngine  # noqa: E402
from jarvis.voice.live_models import LiveLadder  # noqa: E402
from jarvis.voice.timeline import Timeline  # noqa: E402
from jarvis.voice.tools import ToolBox  # noqa: E402

DOMANDE = ["Ciao Jarvis, che ore sono?", "Com'è messo il nodo pve?"]
CHUNK = 1280 * 2  # 80 ms


def question(voice, text) -> bytes:
    cfg = SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0, length_scale=1.1)
    ch = list(voice.synthesize(text, syn_config=cfg))
    return pl._resample(b"".join(c.audio_int16_bytes for c in ch), ch[0].sample_rate, 16000)


async def main(out: Path) -> None:
    os.environ["GEMINI_API_KEY"] = pv._load_gemini_key()
    out.mkdir(parents=True, exist_ok=True)
    voice = PiperVoice.load(str(HERE.parent / "voices" / "it_IT-paola-medium.onnx"))
    questions = [question(voice, q) for q in DOMANDE]
    tl = Timeline(net_margin=0.3)
    vc = VoiceConfirmer(tl)
    box = ToolBox(vc, on_sleep=lambda: None)
    turn = {"i": -1}
    turns = [{"domanda": q, "t_fine": None, "t_audio": None, "audio": bytearray(), "sentito": [], "detto": []}
             for q in DOMANDE]
    said = asyncio.Event()
    connected = asyncio.Event()

    async def sink(e):
        t = turns[turn["i"]] if turn["i"] >= 0 else None
        if e.kind == "connected":
            print("connesso:", e.data, flush=True)
            connected.set()
        elif t is None:
            return
        elif e.kind == "audio":
            if t["t_audio"] is None:
                t["t_audio"] = time.perf_counter()
            t["audio"].extend(e.data)
        elif e.kind == "heard":
            t["sentito"].append(e.data)
        elif e.kind == "said":
            t["detto"].append(e.data)
            said.set()

    eng = LiveEngine(ladder=LiveLadder(), tools=box, timeline=tl, confirmer=vc, sink=sink)
    run = asyncio.create_task(eng.run())
    await asyncio.wait_for(connected.wait(), 15)

    async def stream(pcm: bytes) -> None:
        for i in range(0, len(pcm), CHUNK):
            await eng.send_audio(pcm[i:i + CHUNK])
            await asyncio.sleep(0.08)

    async def silence_until(cond, timeout: float) -> None:
        end = time.perf_counter() + timeout
        while not cond() and time.perf_counter() < end and not run.done():
            await stream(bytes(CHUNK))

    for i, pcm in enumerate(questions):
        turn["i"] = i
        said.clear()
        await stream(pcm)
        turns[i]["t_fine"] = time.perf_counter()
        await silence_until(said.is_set, 25)
        await silence_until(lambda: not tl.jarvis_speaking(), 25)
        await stream(bytes(CHUNK * 12))     # un secondo di pausa: il turno dello strumento può avere una coda

    eng.stop()
    print("fine del motore:", await asyncio.wait_for(run, 10), flush=True)
    results = []
    for i, t in enumerate(turns, 1):
        lat = round(t["t_audio"] - t["t_fine"], 2) if t["t_audio"] and t["t_fine"] else None
        name = f"motore-turno{i}.wav"
        if t["audio"]:
            (out / name).write_bytes(pl._wav(bytes(t["audio"]), 24000))
        results.append({"turno": i, "domanda": t["domanda"], "primo_audio_s": lat, "file": name if t["audio"] else None,
                        "durata_audio_s": round(len(t["audio"]) / 48000, 1),
                        "sentito": " ".join(t["sentito"]), "detto": " ".join(t["detto"])})
        print(json.dumps(results[-1], ensure_ascii=False), flush=True)
    (out / "motore.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
