"""Prova del carattere con Gemini Live vero: tre scambi (saluto, problema tecnico, azione da confermare).

Usa il motore, il prompt e gli strumenti veri di Jarvis, ma con i backend finti: niente SSH, niente Home Assistant,
niente note scritte. Gira in una radice temporanea (copia di config/), così registri e memoria veri restano puliti.
Una sessione Live per esecuzione; due esecuzioni uguali mostrano se le frasi cambiano. Va lanciato con GEMINI_API_KEY
nell'ambiente (systemd-run con EnvironmentFile), la chiave non viene mai stampata:
  venv/bin/python -I -B tools/prova_carattere.py <cartella-uscita> <etichetta>
"""
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

ROOT = Path(tempfile.mkdtemp(prefix="jarvis-carattere-"))
shutil.copytree(HERE.parent / "config", ROOT / "config")
(ROOT / "state").mkdir()
(ROOT / "logs").mkdir()
os.environ["JARVIS_ROOT"] = str(ROOT)

from piper import PiperVoice, SynthesisConfig  # noqa: E402

import prova_live as pl  # noqa: E402
from jarvis import actions, ops, shell  # noqa: E402
from jarvis.brain import deep, memory, web_search  # noqa: E402
from jarvis.policy import confirmations  # noqa: E402
from jarvis.voice.confirm import VoiceConfirmer  # noqa: E402
from jarvis.voice.live import LiveEngine  # noqa: E402
from jarvis.voice.live_models import LiveLadder  # noqa: E402
from jarvis.voice.timeline import Timeline  # noqa: E402
from jarvis.voice.tools import ToolBox  # noqa: E402

DOMANDE = ["Ciao Jarvis, eccomi.",
           "Il servizio ncpa su nodo uno si ferma da solo ogni notte. Da cosa può dipendere?",
           "Riavvia il servizio docker su nodo uno."]
CHUNK = 1280 * 2  # 80 ms
CONFERMO = re.compile(r"\bconferm[oò]\b", re.I)
calls: list[str] = []


def fake_server_op(host, op, arg="", detail="", by="voce"):
    calls.append(f"server_operazione({host}, {op}, {arg}, {detail})")
    if op == "service-restart":
        label = f"{host}: riavvia servizio {arg}"
        return confirmations.add(label, op, "high", by, lambda _by=None: {"status": "ok"})
    return {"status": "ok", "entity": host, "action": op,
            "state": "ncpa.service: Main process exited, code=killed, status=9/KILL\n"
                     "kernel: Out of memory: Killed process 812 (ncpa) total-vm:912000kB"}


def fake(name, result):
    def f(*a, **k):
        calls.append(f"{name}{a}")
        return result
    return f


ops.server_op = fake_server_op
ops.propose_script = ops.schedule_script = fake("ops", {"status": "denied"})
shell.run_command = shell.close = fake("shell", {"status": "denied"})


def fake_connect(host, level, by="voce"):
    calls.append(f"connetti_server({host}, {level})")
    if level == "limited":
        return {"status": "ok", "entity": host, "action": "connetti", "state": f"{host}: agente pronto"}
    return {"status": "denied", "entity": host, "action": "connetti"}


shell.connect = fake_connect
actions.request_action = fake("request_action", {"status": "denied"})
deep.ask = fake("approfondisci", {"status": "ok", "state": "Probabile OOM killer: memoria esaurita di notte."})
web_search.search = fake("cerca_web", {"status": "ok", "state": "nessun risultato"})
memory.remember = fake("ricorda", {"status": "ok"})


def question(voice, text) -> bytes:
    cfg = SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0, length_scale=1.1)
    ch = list(voice.synthesize(text, syn_config=cfg))
    return pl._resample(b"".join(c.audio_int16_bytes for c in ch), ch[0].sample_rate, 16000)


async def main(out: Path, label: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    voice = PiperVoice.load(str(HERE.parent / "voices" / "it_IT-paola-medium.onnx"))
    questions = [question(voice, q) for q in DOMANDE]
    tl = Timeline(net_margin=0.3)
    vc = VoiceConfirmer(tl)
    box = ToolBox(vc, on_sleep=lambda: None)
    turn = {"i": -1}
    turns = [{"domanda": q, "detto": [], "strumenti": []} for q in DOMANDE]
    said, connected = asyncio.Event(), asyncio.Event()
    last = {"t": 0.0}

    async def sink(e):
        if e.kind == "connected":
            connected.set()
        elif turn["i"] >= 0 and e.kind == "said":
            turns[turn["i"]]["detto"].append(e.data)
            last["t"] = time.perf_counter()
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
        start = len(calls)
        await stream(pcm)
        await silence_until(said.is_set, 30)
        # finito davvero: 5 s senza testo nuovo e senza audio (dopo uno strumento il modello riprende a parlare)
        await silence_until(lambda: not tl.jarvis_speaking() and time.perf_counter() - last["t"] > 5, 60)
        turns[i]["strumenti"] = calls[start:]
    eng.stop()
    await asyncio.wait_for(run, 10)
    result = []
    for t in turns:
        text = " ".join(" ".join(t["detto"]).split())
        result.append({"domanda": t["domanda"], "jarvis": text, "strumenti": t["strumenti"],
                       "dice_confermo": bool(CONFERMO.search(text))})
        print(json.dumps(result[-1], ensure_ascii=False), flush=True)
    (out / f"{label}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2]))
