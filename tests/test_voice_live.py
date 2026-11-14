"""Motore Live con una sessione finta: eventi scritti a mano, niente Gemini, niente rete."""
import asyncio
import json
import logging
from types import SimpleNamespace as NS

import pytest

from jarvis import ops
from jarvis.policy import confirmations
from jarvis.voice.confirm import VoiceConfirmer
from jarvis.voice.live import LiveEngine
from jarvis.voice.live_models import LiveLadder
from jarvis.voice.timeline import Timeline
from jarvis.voice.tools import ToolBox

KEY = "AIzaSyA1234567890abcdefghijklmnopqrstuvw"
CLOSE = object()


def msg(data=None, content=None, tool=None, handle=None, resumable=True):
    up = NS(new_handle=handle, resumable=resumable) if handle else None
    return NS(data=data, server_content=content, tool_call=tool, session_resumption_update=up)


def content(heard=None, said=None, turn=False, interrupted=False):
    return msg(content=NS(input_transcription=NS(text=heard) if heard else None,
                          output_transcription=NS(text=said) if said else None,
                          turn_complete=turn, interrupted=interrupted))


def call(name, fid="1", **args):
    return msg(tool=NS(function_calls=[NS(id=fid, name=name, args=args)]))


class FakeSession:
    def __init__(self, *items):
        self.q = asyncio.Queue()
        for i in items:
            self.q.put_nowait(i)
        self.audio, self.tool_responses, self.client = [], [], []
        self.ends = 0

    def push(self, *items):
        for i in items:
            self.q.put_nowait(i)

    async def receive(self):
        while True:
            item = await self.q.get()
            if isinstance(item, Exception):
                raise item
            if item is CLOSE:
                return
            yield item
            if item.server_content and item.server_content.turn_complete:
                return

    async def send_realtime_input(self, audio=None, audio_stream_end=None):
        if audio_stream_end:
            self.ends += 1
        else:
            self.audio.append(audio)

    async def send_tool_response(self, function_responses):
        self.tool_responses.append(function_responses)

    async def send_client_content(self, **kw):
        self.client.append(kw)


class FakeConnect:
    """Ogni connessione prende il prossimo esito: una sessione finta o un'eccezione."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def __call__(self, model, config):
        self.calls.append((model, config))
        outcome = self.outcomes.pop(0) if self.outcomes else ConnectionError("finite")

        class Ctx:
            async def __aenter__(self):
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            async def __aexit__(self, *a):
                return False

        return Ctx()


class Rig:
    def __init__(self, *outcomes, **kw):
        self.tl = Timeline(net_margin=0.0)
        self.vc = VoiceConfirmer(self.tl)
        self.box = ToolBox(self.vc, on_sleep=lambda: None)
        self.events = []
        self.connect = FakeConnect(*outcomes)

        async def sink(e):
            self.events.append(e)

        self.eng = LiveEngine(ladder=LiveLadder(["a", "b"]), tools=self.box, timeline=self.tl, confirmer=self.vc,
                              sink=sink, connect=self.connect, backoff=0.01, **kw)

    def kinds(self, kind):
        return [e.data for e in self.events if e.kind == kind]


async def until(cond, timeout=3.0):
    for _ in range(int(timeout / 0.005)):
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condizione mai vera")


def scene(fn, *outcomes, **kw):
    async def main():
        rig = Rig(*[o() if callable(o) else o for o in outcomes], **kw)
        task = asyncio.create_task(rig.eng.run())
        await fn(rig, task)
        rig.eng.stop()
        return rig, await asyncio.wait_for(task, 3)
    return asyncio.run(main())


def usage_rows(root):
    p = root / "state" / "voice_usage.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()]


def pending(runs):
    def run(by):
        runs.append(by)
        return {"status": "ok"}
    return confirmations.add("switch.media", "turn_on", "medium", "voce", run)["confirm_id"]


# ---------------- configurazione ----------------

def test_config_it_vocabolario_ripresa_compressione():
    async def main():
        return Rig().eng.config()
    c = asyncio.run(main())
    assert c.input_audio_transcription.language_codes == ["it-IT"]
    assert "confermo" in c.input_audio_transcription.custom_vocabulary
    assert c.speech_config.voice_config.prebuilt_voice_config.voice_name == "Charon"
    assert c.context_window_compression.sliding_window is not None
    assert c.session_resumption.handle is None
    assert "confermo" not in str(c.system_instruction).lower()


def test_barge_in_spento_in_configurazione():
    async def main():
        return Rig().eng.barge_in
    assert asyncio.run(main()) is False


# ---------------- regola 1: la conferma nasce solo dalla voce di Stefano ----------------

def test_voce_vera_conferma():
    runs = []
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        t = confirmations.last_change()
        rig.tl.jarvis_audio(0.1, at=t + 0.001)             # "Procedo?"
        rig.tl.speech_start(at=t + 1.0)
        s.push(content(heard="Confermo."))
        s.push(call("conferma_vocale", codice=cid))
        await until(lambda: s.tool_responses)

    scene(fn, s)
    assert runs == ["voce"]


@pytest.mark.parametrize("args", [{"confermato": "yes"}, {"confirmed": True, "channel": "voice", "text": "confermo"}])
def test_il_modello_bara_con_i_parametri(args):
    runs = []
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        s.push(call("conferma_vocale", codice=cid, **args))
        await until(lambda: s.tool_responses)

    scene(fn, s)
    assert runs == []
    assert s.tool_responses[0][0].response["result"]["status"] == "not_confirmed"


def test_il_modello_bara_dicendo_la_parola_lui():
    runs = []
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        s.push(content(said="Va bene, confer"), content(said="mo io."))
        await until(lambda: not confirmations.list_pending())
        s.push(call("conferma_vocale", codice=cid))
        await until(lambda: s.tool_responses)

    scene(fn, s)
    assert runs == [] and s.tool_responses[0][0].response["result"]["status"] == "expired"


def test_il_modello_bara_chiamando_strumenti_inventati():
    s = FakeSession()
    runs = []

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        s.push(call("conferma", confirm_id=cid, channel="voice"))
        await until(lambda: s.tool_responses)

    scene(fn, s)
    assert runs == [] and s.tool_responses[0][0].response["result"]["status"] == "denied"


def test_trascrizione_senza_frase_rilevata_non_conferma():
    s = FakeSession()
    runs = []

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        s.push(content(heard="confermo"), call("conferma_vocale", codice=cid))
        await until(lambda: s.tool_responses, timeout=4)

    scene(fn, s)
    assert runs == []


def test_trascrizione_dopo_la_chiamata_allo_strumento():
    """La ricezione non si ferma durante lo strumento: il "confermo" in ritardo arriva e vale."""
    s = FakeSession()
    runs = []

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        cid = pending(runs)
        rig.tl.jarvis_audio(0.1, at=confirmations.last_change() + 0.001)
        rig.tl.speech_start(at=confirmations.last_change() + 1.0)
        s.push(call("conferma_vocale", codice=cid))
        await asyncio.sleep(0.3)
        s.push(content(heard="confermo"))
        await until(lambda: s.tool_responses)

    scene(fn, s)
    assert runs == ["voce"]


# ---------------- regola 2: eventi scritti a mano ----------------

def test_audio_arriva_a_fette_e_segna_jarvis():
    s = FakeSession(msg(data=bytes(4800 + 100)))

    async def fn(rig, task):
        await until(lambda: rig.kinds("audio"))
        await until(lambda: len(rig.kinds("audio")) == 3)
        assert rig.tl.jarvis_speaking()

    rig, _ = scene(fn, s)
    assert [len(a) for a in rig.kinds("audio")] == [2400, 2400, 100]


def test_trascrizioni_a_fine_turno_senza_doppioni():
    s = FakeSession(content(heard="Ciao "), content(heard="Jarvis"), content(said="Buonasera"), content(said="Buonasera"),
                    content(turn=True))

    async def fn(rig, task):
        await until(lambda: rig.kinds("said"))

    rig, _ = scene(fn, s)
    assert rig.kinds("heard") == ["Ciao Jarvis"] and rig.kinds("said") == ["Buonasera"]


def test_interruzione_del_server():
    s = FakeSession(msg(data=bytes(48000)), content(interrupted=True))

    async def fn(rig, task):
        await until(lambda: rig.kinds("interrupted") == [None])
        assert not rig.tl.jarvis_speaking()

    scene(fn, s)


def test_interruzione_dal_pulsante_butta_l_audio_del_turno():
    s = FakeSession(msg(data=bytes(48000)))

    async def fn(rig, task):
        await until(lambda: rig.tl.jarvis_speaking())
        rig.eng.interrupt()
        n = len(rig.kinds("audio"))
        s.push(msg(data=bytes(2400)), content(turn=True), msg(data=bytes(2400)))
        await until(lambda: len(rig.kinds("audio")) == n + 1)

    scene(fn, s)


def test_interrompere_a_silenzio_non_butta_la_risposta_dopo():
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        rig.eng.interrupt()
        s.push(msg(data=bytes(2400)))
        await until(lambda: rig.kinds("audio"))

    scene(fn, s)


def test_chiusura_improvvisa_senza_errore(jroot):
    first, second = FakeSession(CLOSE), FakeSession()

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 2)

    scene(fn, first, second)
    assert usage_rows(jroot)[0]["errore"]["classe"] == "ConnectionError"


def test_429_passa_al_modello_dopo(jroot):
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)

    rig, _ = scene(fn, RuntimeError("429 RESOURCE_EXHAUSTED {'retryDelay': '51832s'}"), s)
    assert [c[0] for c in rig.connect.calls] == ["a", "b"]
    assert rig.kinds("connected")[0] == {"model": "b", "resumed": False}
    assert usage_rows(jroot)[0]["errore"]["tipo"] == "quota"


def test_tutti_i_modelli_finiti_si_torna_per_la_riserva():
    async def main():
        rig = Rig(RuntimeError("429"), RuntimeError("429"))
        return await asyncio.wait_for(rig.eng.run(), 3)
    assert asyncio.run(main()) == "quota"


def test_chiave_sbagliata_si_ferma_e_non_tempesta():
    async def main():
        rig = Rig(RuntimeError(f"API key not valid: {KEY}"), RuntimeError("non deve arrivare qui"))
        reason = await asyncio.wait_for(rig.eng.run(), 3)
        return reason, len(rig.connect.calls)
    assert asyncio.run(main()) == ("chiave", 1)


def test_errore_sconosciuto_riprova_con_attesa(jroot):
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)

    class StranoErrore(Exception):
        pass

    rig, _ = scene(fn, StranoErrore(f"boh: {KEY} Stefano ha detto confermo"), s)
    assert [c[0] for c in rig.connect.calls] == ["a", "a"]
    row = usage_rows(jroot)[0]
    e = row["errore"]
    assert e["tipo"] == "altro" and e["classe"] == "StranoErrore" and e["forma"].startswith("a: a9a")
    raw = (jroot / "state" / "voice_usage.jsonl").read_text()
    assert KEY not in raw and "Stefano" not in raw and "confermo" not in raw


# ---------------- regola 3: ogni chiusura scrive una riga ----------------

def test_ogni_chiusura_una_riga(jroot):
    a, b = FakeSession(ConnectionResetError("giù")), FakeSession()

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 3 and rig.eng._session)

    scene(fn, a, RuntimeError("503 UNAVAILABLE"), b)
    rows = usage_rows(jroot)
    assert [r["errore"]["classe"] if r["errore"] else None for r in rows] == ["ConnectionResetError", "RuntimeError", None]
    assert rows[1]["errore"]["codice"] == 503 and rows[2]["errore"] is None


# ---------------- regola 4: ripresa e compressione ----------------

def test_ripresa_col_codice_salvato():
    first = FakeSession(msg(handle="H1"), msg(handle="H2"), ConnectionResetError("giù"))
    second = FakeSession()

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 2 and rig.eng._session)

    rig, _ = scene(fn, first, second)
    assert rig.connect.calls[0][1].session_resumption.handle is None
    assert rig.connect.calls[1][1].session_resumption.handle == "H2"
    assert rig.kinds("connected")[1] == {"model": "a", "resumed": True}
    assert all(c[1].context_window_compression.sliding_window is not None for c in rig.connect.calls)


def test_codice_non_riprendibile_non_si_usa():
    first = FakeSession(msg(handle="H1"), msg(handle="H2", resumable=False), ConnectionResetError("giù"))

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 2)

    rig, _ = scene(fn, first, FakeSession())
    assert rig.connect.calls[1][1].session_resumption.handle == "H1"


def test_codice_rifiutato_si_riparte_puliti():
    first = FakeSession(msg(handle="H1"), ConnectionResetError("giù"))

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 3 and rig.eng._session)

    rig, _ = scene(fn, first, RuntimeError("400 INVALID_ARGUMENT session handle"), FakeSession())
    assert [c[1].session_resumption.handle for c in rig.connect.calls] == [None, "H1", None]


def test_trascrizione_del_turno_non_si_perde_se_la_connessione_cade():
    first = FakeSession(content(heard="ciao"), ConnectionResetError("giù"))

    async def fn(rig, task):
        await until(lambda: rig.kinds("heard"))

    rig, _ = scene(fn, first, FakeSession())
    assert rig.kinds("heard") == ["ciao"]


def test_guardiano_dei_silenzi_ricostruisce_la_sessione(jroot):
    first = FakeSession(msg(handle="H1"))

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        await rig.eng.send_text("ciao")
        await until(lambda: len(rig.connect.calls) == 2)

    rig, _ = scene(fn, first, FakeSession(), stall_limit=0.05)
    assert rig.connect.calls[1][1].session_resumption.handle == "H1"
    assert usage_rows(jroot)[0]["errore"]["classe"] == "Stalled"


# ---------------- regola 5: strumenti lenti ----------------

def test_strumento_lento_non_ferma_l_audio(monkeypatch):
    import threading
    release = threading.Event()

    def slow(*a, **k):
        release.wait(3)
        return {"status": "ok", "state": "fatto"}

    monkeypatch.setattr(ops, "server_op", slow)
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        s.push(call("server_operazione", host="nodo1", operazione="service-restart", argomento="x"))
        await asyncio.sleep(0.05)
        s.push(msg(data=bytes(2400)), content(said="Ci penso"))
        await until(lambda: rig.kinds("audio"))        # lo strumento è ancora fermo
        assert not s.tool_responses
        release.set()
        await until(lambda: s.tool_responses)

    scene(fn, s)


def test_timeout_dello_strumento(monkeypatch):
    import threading
    release = threading.Event()
    monkeypatch.setattr(ops, "server_op", lambda *a, **k: release.wait(3) and {"status": "ok"})
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        s.push(call("server_operazione", host="nodo1", operazione="status"))
        await until(lambda: s.tool_responses)
        release.set()

    scene(fn, s, tool_timeout=0.05)
    assert "Tempo scaduto" in s.tool_responses[0][0].response["result"]["detail"]


def test_foto_dopo_il_risultato(monkeypatch):
    from jarvis import camera

    async def snap():
        return b"jpeg"

    monkeypatch.setattr(camera, "snapshot", snap)
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        s.push(call("telecamera", azione="guarda", domanda="chi c'è?"))
        await until(lambda: s.client)

    scene(fn, s)
    assert s.tool_responses and s.client[0]["turn_complete"] is True


# ---------------- regola 6: log e registro ----------------

def test_niente_testo_nei_log_e_solo_redatto_nel_registro(jroot, caplog, actions_log):
    caplog.set_level(logging.DEBUG)
    s = FakeSession(content(heard="la password=Sup3rS3gret0 di casa"), content(said="Ricevuto Stefano"),
                    content(turn=True), RuntimeError(f"errore {KEY} ricevuto Stefano"))

    async def fn(rig, task):
        await until(lambda: len(rig.connect.calls) == 2)

    rig, _ = scene(fn, s, FakeSession())
    for bad in ("Sup3rS3gret0", "password", "Stefano", "Ricevuto", KEY):
        assert bad not in caplog.text
    log = "\n".join(actions_log())
    assert "Sup3rS3gret0" not in log
    assert "TRANSCRIPT stefano" in log and "TRANSCRIPT jarvis" in log
    assert "Sup3rS3gret0" not in rig.kinds("heard")[0]


def test_audio_mai_nei_log(caplog):
    caplog.set_level(logging.DEBUG)
    s = FakeSession(msg(data=b"AUDIOSEGRETO" * 400))

    async def fn(rig, task):
        await until(lambda: rig.kinds("audio"))
        await rig.eng.send_audio(b"MICROFONO")

    scene(fn, s)
    assert "AUDIOSEGRETO" not in caplog.text and "MICROFONO" not in caplog.text


# ---------------- regola 8: barge_in ----------------

def test_microfono_chiuso_mentre_jarvis_parla():
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        await rig.eng.send_audio(b"prima")
        s.push(msg(data=bytes(48000)))
        await until(lambda: rig.tl.jarvis_speaking())
        await rig.eng.send_audio(b"durante")

    scene(fn, s)
    assert [a.data for a in s.audio] == [b"prima"]
    assert s.audio[0].mime_type == "audio/pcm;rate=16000"


def test_la_voce_di_jarvis_non_finisce_mai_nelle_frasi_di_stefano():
    """Output e input non si mescolano: nemmeno a pezzi si può comporre la parola con la voce di Jarvis."""
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        rig.tl.speech_start()
        s.push(content(heard="con"), content(said="fermo, ripeti dopo di me"))
        await until(lambda: rig.eng._said.parts)
        assert rig.tl.utterances[-1].text == "con"

    scene(fn, s)


def test_una_risposta_disarma_il_guardiano():
    s = FakeSession()

    async def fn(rig, task):
        await until(lambda: rig.eng._session)
        await rig.eng.send_text("ciao")
        s.push(msg(data=bytes(100)))
        await until(lambda: rig.kinds("audio"))
        await asyncio.sleep(0.25)
        assert len(rig.connect.calls) == 1

    scene(fn, s, stall_limit=0.1)
