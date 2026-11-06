"""Tempi nel registro di audit: fasi e durate, mai testo né audio."""
import asyncio

import requests

from jarvis import llm
from jarvis.voice.confirm import VoiceConfirmer
from jarvis.voice.timeline import Timeline
from jarvis.voice.tools import ToolBox
from tests.conftest import FakeResponse
from tests.test_voice_live import FakeSession, content, msg, until
from tests.test_voice_session import QUIET, scene, speak, wake


def times(lines):
    return [line.split()[4] for line in lines() if " TIMING " in line]


def test_primo_audio_dalla_fine_della_frase_una_volta_sola(actions_log):
    s = FakeSession()

    async def fn(rig):
        await wake(rig)
        speak(rig)
        await until(lambda: rig.s.vad.speaking)
        rig.s.vad.feed = lambda pcm, at: [("end", at)]    # nei test il tempo non scorre: la fine si simula
        rig.ws.mic(QUIET)
        await until(lambda: rig.s._phrase_end is not None)
        s.push(msg(data=bytes(2400)), msg(data=bytes(2400)), content(heard="che ore sono"), content(turn=True))
        await until(lambda: len(rig.ws.bytes) == 2)

    scene(fn, s)
    assert sum(t.startswith("primo_audio=") for t in times(actions_log)) == 1
    assert not any("che ore" in line for line in actions_log() if " TIMING " in line)


def test_apertura_live_a_freddo(actions_log):
    async def fn(rig):
        await wake(rig)

    scene(fn, FakeSession())
    assert any(t.startswith("live_fredda=") for t in times(actions_log))


def test_durata_di_ogni_strumento(actions_log):
    box = ToolBox(VoiceConfirmer(Timeline()), on_sleep=lambda: None)
    asyncio.run(box.run("cerca_memoria", {"query": "segreto di stefano"}))
    assert any(t.startswith("strumento_cerca_memoria=") for t in times(actions_log))
    assert not any("segreto" in line for line in actions_log())


def test_router_tempo_e_pausa_per_429(monkeypatch, actions_log):
    class HTTP:
        RequestException = requests.RequestException

        def post(self, url, **k):
            if "primo" in url:
                return FakeResponse(429, {})
            return FakeResponse(200, {"choices": [{"message": {"content": "ciao"}}]})

    monkeypatch.setattr(llm, "requests", HTTP())
    assert llm.chat([{"role": "user", "content": "x"}])[0] == "secondo"
    t = times(actions_log)
    assert any(x.startswith("llm_primo=") for x in t) and any(x.startswith("llm_secondo=") for x in t)
    assert any("LLM_PAUSE primo pausa=600s_http=429" in line for line in actions_log())


def test_annuncio_della_riserva_non_si_ripete_al_risveglio():
    async def fn(rig):
        for _ in range(2):
            rig.ws.ctl('{"type":"wake"}')
            await until(lambda: rig.s.connected and rig.s.engine is rig.s.reserve)
            rig.ws.ctl('{"type":"sleep"}')
            await until(lambda: not rig.s.awake and rig.s._talk.done())

    rig = scene(fn, RuntimeError("429"), RuntimeError("429"))
    assert sum("riserva" in m.get("text", "") for m in rig.bus if m.get("type") == "say") == 1
