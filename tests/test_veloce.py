"""Percorso veloce (comandi noti senza Live), chiusura di Live da fermo, audio solo con la voce, minuti per percorso."""
import asyncio
import json
import time

import pytest
import yaml

from jarvis import settings
from jarvis.policy import confirmations
from jarvis.voice import fast, usage
from jarvis.voice.live import END_SILENCE
from tests.test_voice_live import FakeSession, msg
from tests.test_voice_session import QUIET, VOICE, scene, speak, until, wake


class FakeSTT:
    size = "finto"

    def __init__(self, text):
        self.text, self.heard = text, []

    def __call__(self, pcm):
        self.heard.append(pcm)
        return self.text


async def phrase(rig):
    speak(rig)
    for _ in range(6):
        await asyncio.sleep(0.15)        # il rilevatore misura il silenzio dagli arrivi
        rig.ws.mic(QUIET)


@pytest.fixture
def requests_seen(monkeypatch):
    seen = []

    async def handle(entity, action, by, *extra):
        seen.append((entity, action, by))
        return {"status": "ok", "state": "on"}

    monkeypatch.setattr(fast.hub, "handle_request", handle)
    return seen


def log_text():
    return (settings.get().root / "logs" / "actions.log").read_text()


# ---------------- riconoscimento ----------------

@pytest.mark.parametrize("text, plan", [
    ("Che ore sono?", ("ora",)),
    ("che tempo fa domani?", ("meteo", "weather.casa", True)),
    ("Accendi la luce prova.", ("azione", "light.prova", "turn_on")),
    ("Spenni la luce prova", ("azione", "light.prova", "turn_off")),    # Whisper sbaglia, il verbo si capisce
    ("come sta nodo1?", ("server", "nodo1")),
    ("La luce prova è accesa?", ("leggi", "light.prova")),
])
def test_comandi_noti(text, plan):
    assert fast.match(text) == plan


@pytest.mark.parametrize("text", [
    "spegni la presa media",                        # medium: la conferma a voce la gestisce Live
    "spegni switch alta",                           # high
    "riavvia il pulsante riavvia",                  # verbo sconosciuto
    "accendi la luce prova e spegni la presa media",  # due comandi
    "accendi la luce prova del soggiorno grande",   # troppe parole non spiegate
    "accendi il pc",                                # wol.pc_windows non è nelle entità di prova
    "raccontami una barzelletta",
    "confermo",
    "",
])
def test_nel_dubbio_va_a_live(text):
    assert fast.match(text) is None


def _casa(scene):
    (settings.get().config_dir / "casa.yaml").write_text(yaml.safe_dump({"scene": scene}))


def test_scena_solo_se_tutti_i_passi_sono_low():
    _casa({"prova": {"frasi": ["serata tranquilla"], "azioni": [{"entity": "light.prova", "azione": "turn_on"}]},
           "rischiosa": {"frasi": ["tutto spento"], "azioni": [{"entity": "light.prova", "azione": "turn_off"},
                                                              {"entity": "switch.media", "azione": "turn_off"}]}})
    assert fast.match("Jarvis, serata tranquilla") == ("scena", "prova")
    assert fast.match("tutto spento") is None


def test_eco_delle_parole_suggerite():
    assert fast.echo_of_hint("Luci, luce, lampada.")
    assert not fast.echo_of_hint("Accendi la luce.")


def test_risposte(requests_seen, monkeypatch):
    assert fast._clock(time.struct_time((2026, 11, 14, 21, 5, 0, 0, 0, 0))) == "Sono le 21 e 5."
    assert fast._clock(time.struct_time((2026, 11, 14, 1, 0, 0, 0, 0, 0))) == "È l'una in punto."
    assert asyncio.run(fast.run(("azione", "light.prova", "turn_on"))) == "Fatto."
    assert requests_seen == [("light.prova", "turn_on", "veloce")]

    async def weather(entity, action, by, *extra):
        return {"status": "ok", "adesso": "sereno, 20°, umidità 50%", "previsioni": ["oggi: sole", "domani 15/11: pioggia 3 mm"]}
    monkeypatch.setattr(fast.hub, "handle_request", weather)
    assert asyncio.run(fast.run(("meteo", "weather.casa", False))) == "Adesso sereno, 20 gradi, umidità 50 per cento."
    assert asyncio.run(fast.run(("meteo", "weather.casa", True))) == "Domani: pioggia 3 millimetri."
    assert fast._spoken("domani 15/11: max 17.8°, vento 6.1 km/h") == "domani: max 18 gradi, vento 6 chilometri orari"

    async def denied(entity, action, by, *extra):
        return {"status": "denied"}
    monkeypatch.setattr(fast.hub, "handle_request", denied)
    assert asyncio.run(fast.run(("azione", "light.prova", "turn_on"))) == "Non ci sono riuscito."
    monkeypatch.setattr(fast.ops, "server_op", lambda host, op, by: {"status": "error"})
    assert asyncio.run(fast.run(("server", "nodo1"))) == "nodo1 non risponde."


# ---------------- nella sessione ----------------

def test_comando_noto_senza_aprire_live(requests_seen):
    stt = FakeSTT("Accendi la luce prova.")

    async def fn(rig):
        rig.ws.ctl('{"type":"wake"}')
        await until(lambda: rig.s.awake)
        await phrase(rig)
        await until(lambda: rig.ws.bytes and not rig.s._fast_tasks)

    rig = scene(fn, FakeSession(), fast_stt=stt)
    assert rig.connect.calls == [] and requests_seen == [("light.prova", "turn_on", "veloce")]
    assert stt.heard[0] == bytes(16000) and VOICE in stt.heard[1]     # prima il riscaldamento
    assert [m["text"] for m in rig.bus if m.get("type") == "heard"] == ["Accendi la luce prova."]
    assert [m["engine"] for m in rig.bus if m.get("type") == "voice"] == ["veloce"]
    assert "primo_audio_veloce=" in log_text()
    rows = [json.loads(x) for x in (settings.get().state_dir / "voice_usage.jsonl").read_text().splitlines()]
    assert [r["modello"] for r in rows] == ["veloce"]


@pytest.mark.parametrize("text", ["raccontami una barzelletta", "spegni la presa media"])
def test_frase_non_riconosciuta_apre_live_con_la_frase(text, requests_seen):
    s = FakeSession()

    async def fn(rig):
        rig.ws.ctl('{"type":"wake"}')
        await until(lambda: rig.s.awake)
        await phrase(rig)
        await until(lambda: s.ends)
        s.push(msg(data=bytes(2400)))
        await until(lambda: rig.ws.bytes)

    rig = scene(fn, s, fast_stt=FakeSTT(text))
    assert len(rig.connect.calls) == 1 and requests_seen == []
    assert VOICE in b"".join(a.data for a in s.audio)          # Live sente la frase com'era
    assert "primo_audio_apertura=" in log_text()


def test_il_rumore_non_apre_live():
    async def fn(rig):
        rig.ws.ctl('{"type":"wake"}')
        await until(lambda: rig.s.awake)
        await phrase(rig)
        await until(lambda: rig.s.fast_stt.heard and not rig.s._fast_tasks)

    assert scene(fn, FakeSession(), fast_stt=FakeSTT("")).connect.calls == []


def test_live_si_chiude_da_fermo_e_si_riapre_alla_frase_dopo():
    first, second = FakeSession(msg(handle="H1")), FakeSession()

    async def fn(rig):
        rig.ws.ctl('{"type":"wake"}')
        await until(lambda: rig.s.awake)
        await phrase(rig)
        await until(lambda: rig.s.connected)
        await until(lambda: not rig.s.connected and not rig.s._engine_on())
        assert rig.s.awake
        await phrase(rig)
        await until(lambda: second.ends)

    rig = scene(fn, first, second, fast_stt=FakeSTT("raccontami una barzelletta"), live_idle=0.2)
    assert rig.connect.calls[1][1].session_resumption.handle == "H1"
    assert [m["engine"] for m in rig.bus if m.get("type") == "voice"] == ["veloce", "live", "veloce", "live"]


def test_live_non_si_chiude_con_una_conferma_in_attesa():
    async def fn(rig):
        await wake(rig)
        confirmations.add("x", "y", "medium", "voce", lambda by: {})
        await asyncio.sleep(0.4)
        assert rig.s.connected

    scene(fn, FakeSession(), live_idle=0.1)


def test_a_live_arriva_solo_la_voce_e_la_fine_della_frase():
    s = FakeSession()

    async def fn(rig):
        await wake(rig)
        for _ in range(3):
            rig.ws.mic(QUIET)
        await asyncio.sleep(0.05)
        assert s.audio == []
        await phrase(rig)
        await until(lambda: s.ends == 1)

    scene(fn, s)
    assert s.audio and all(a.data != QUIET for a in s.audio[:2])
    assert s.audio[-1].data == END_SILENCE          # senza silenzio Gemini non risponde (provato)


# ---------------- minuti per giorno e per percorso ----------------

def test_minuti_per_giorno_e_percorso():
    now = time.mktime((2026, 11, 14, 12, 0, 0, 0, 0, -1))
    rows = [("2026-11-14T10:00:00", "gemini-3.8-live", 120), ("2026-11-14T10:05:00", "veloce", 1.5),
            ("2026-11-14T10:06:00", "veloce", 1.5), ("2026-11-13T09:00:00", "riserva", 60),
            ("2026-11-12T09:00:00", "gemini-3.8-live", 300), ("2026-11-01T09:00:00", "gemini-3.8-live", 999)]
    with open(settings.get().state_dir / "voice_usage.jsonl", "w") as f:
        for ora, modello, durata in rows:
            f.write(json.dumps({"ora": ora, "modello": modello, "durata_s": durata, "errore": None}) + "\n")
        f.write("non json\n")
    w = usage.week(now)
    days = {d["giorno"]: d for d in w["giorni"]}
    assert len(days) == 7 and "2026-11-01" not in days
    assert days["2026-11-14"] == {"giorno": "2026-11-14", "live_min": 2.0, "live_sessioni": 1, "riserva_min": 0,
                                  "veloce_comandi": 2, "veloce_min": 0.1}
    assert days["2026-11-13"]["riserva_min"] == 1.0 and days["2026-11-12"]["live_min"] == 5.0
    assert w["media_live_min"] == 1.0                      # (2 + 5) / 7


def test_hud_mostra_minuti_per_percorso():
    from jarvis import hud
    from jarvis.web import routes_voice
    html = open(routes_voice.__file__.replace("routes_voice.py", "static/hud.html")).read()
    assert "weekRows(q.settimana)" in html and "media_live_min" in html and "veloce_comandi" in html
    assert "settimana" in hud.snapshot.__code__.co_names or "week" in hud.snapshot.__code__.co_names


def test_senza_modelli_resta_solo_live():
    def broken(pcm):
        raise FileNotFoundError("modello")
    stt = FakeSTT("x")
    stt.__class__ = type("Rotto", (FakeSTT,), {"__call__": lambda self, pcm: broken(pcm)})

    async def fn(rig):
        await until(lambda: rig.s.fast_stt is None)
        await wake(rig)                         # come prima: Live al risveglio

    rig = scene(fn, FakeSession(), fast_stt=stt)
    assert len(rig.connect.calls) == 1


def test_modelli_che_si_rompono_dopo_il_risveglio_mandano_la_frase_a_live():
    s = FakeSession()

    async def fn(rig):
        rig.ws.ctl('{"type":"wake"}')
        await until(lambda: rig.s.awake)
        rig.s.fast_stt = None                   # come se il riscaldamento fosse fallito adesso
        await phrase(rig)
        await until(lambda: s.ends)

    rig = scene(fn, s, fast_stt=FakeSTT("che ore sono"))
    assert len(rig.connect.calls) == 1
