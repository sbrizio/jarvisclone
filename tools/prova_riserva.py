"""Prova vera della riserva: una frase, un giro di cervello con uno strumento, voce Piper. E una ricerca web.

Le chiavi le porta l'ambiente (EnvironmentFile, come il servizio): qui non si legge il .env. Si lancia con:
  systemd-run --wait --pipe -p User=jarvis -p EnvironmentFile=/opt/jarvis-v2/.env -p Environment=JARVIS_ROOT=/opt/jarvis-v2 \
    /opt/jarvis-v2/venv/bin/python -I -B /opt/jarvis-v2/tools/prova_riserva.py /opt/jarvis-v2/state/prova-riserva
"""
import asyncio
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

import prova_live as pl  # noqa: E402
from jarvis import llm  # noqa: E402
from jarvis.brain import web_search  # noqa: E402
from jarvis.voice.confirm import VoiceConfirmer  # noqa: E402
from jarvis.voice.fallback import Piper, ReserveEngine  # noqa: E402
from jarvis.voice.timeline import Timeline  # noqa: E402
from jarvis.voice.tools import ToolBox  # noqa: E402

DOMANDA = "Com'è messo il nodo pve?"


async def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tl = Timeline()
    vc = VoiceConfirmer(tl)
    box = ToolBox(vc, on_sleep=lambda: None)
    audio, said, heard = bytearray(), [], []
    marks = {}

    async def sink(e):
        if e.kind == "audio":
            marks.setdefault("audio", time.perf_counter())
            audio.extend(e.data)
        elif e.kind == "said":
            said.append(e.data)
        elif e.kind == "heard":
            heard.append(e.data)

    def chat(msgs, tools, max_tokens):
        t = time.perf_counter()
        name, msg, usage = llm.chat(msgs, tools, max_tokens)
        calls = [(c["function"]["name"], c["function"]["arguments"]) for c in msg.get("tool_calls") or []]
        print(f"cervello: {name} {time.perf_counter() - t:.2f} s, strumenti {calls}", flush=True)
        return name, msg, usage

    eng = ReserveEngine(tools=box, timeline=tl, confirmer=vc, sink=sink, chat=chat)
    run = asyncio.create_task(eng.run())
    while not tl.jarvis or tl.jarvis_speaking():     # l'annuncio deve essere finito davvero (Piper si carica ora)
        await asyncio.sleep(0.05)
    tts = Piper()
    pcm = pl._resample(tts(DOMANDA), 24000, 16000)
    marks.clear()
    audio.clear()
    tl.speech_start()
    eng.speech("start")
    await eng.send_audio(pcm)
    tl.speech_end()
    eng.speech("end")
    t0 = time.perf_counter()
    while len(said) < 2 or "audio" not in marks:
        await asyncio.sleep(0.05)
    print("sentito:", heard, flush=True)
    print("detto:", said[1], flush=True)
    print("primo audio dopo", round(marks["audio"] - t0, 2), "s dalla fine della frase", flush=True)
    while tl.jarvis_speaking() or not eng.idle:
        await asyncio.sleep(0.1)
    eng.stop()
    await run
    (out / "riserva-turno.wav").write_bytes(pl._wav(bytes(audio), 24000))
    t1 = time.perf_counter()
    res = await asyncio.to_thread(web_search.search, "Proxmox VE ultima versione")
    print("ricerca web:", res["status"], len(res["state"]), "caratteri,", round(time.perf_counter() - t1, 2), "s", flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1])))
