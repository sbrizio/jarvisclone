"""Audio locale: eco, rilevatore di voce e wake word, su audio sintetico. Nessuna rete."""
import threading
from pathlib import Path

import numpy as np
import pytest

from jarvis.voice import vad as vad_mod
from jarvis.voice.echo import EchoGuard, pcm_level
from jarvis.voice.vad import FRAME, SpeechDetector
from jarvis.voice.wake import FRAME as WAKE_FRAME, WakeWord

ROOT = Path(__file__).resolve().parent.parent
OW = ROOT / "models" / "openwakeword"
PAOLA = ROOT / "voices" / "it_IT-paola-medium.onnx"
needs_models = pytest.mark.skipif(not (OW / "silero_vad.onnx").exists() or not PAOLA.exists(),
                                  reason="modelli fuori da git non presenti")


def voice(seconds, sr, formants, gain=8000.0, f0=120.0):
    """Suono simile a una voce: armoniche di f0 con energia intorno alle formanti."""
    t = np.arange(int(seconds * sr)) / sr
    x = np.zeros(t.size)
    for h in range(1, int(sr / 2 / f0)):
        f = h * f0
        x += sum(np.exp(-((f - c) / 120) ** 2) for c in formants) * np.sin(2 * np.pi * f * t)
    return (gain * x / np.abs(x).max()).astype(np.int16)


def blocks(x, size=1024):
    return [x[i:i + size] for i in range(0, x.size - size + 1, size)]


JARVIS, STEFANO = (500, 1500, 2500), (900, 3000, 4500)


# ---------------- eco ----------------

def calibrated_guard(rate_out=24000):
    """Una stanza che restituisce la voce di Jarvis attenuata: l'EchoGuard la impara."""
    g = EchoGuard()
    out, mic = voice(4, rate_out, JARVIS), voice(4, 16000, JARVIS, gain=3000)
    for i, (o, m) in enumerate(zip(blocks(out, 1536), blocks(mic))):
        t = 10 + i * 0.064
        g.note_output(o, rate_out, pcm_level(o), when=t)
        g.is_user_speech(m, 16000, pcm_level(m), when=t + 0.02)
    return g, 10 + i * 0.064


def test_eco_riconosciuta_anche_con_frequenze_diverse():
    g, t = calibrated_guard()
    m = blocks(voice(1, 16000, JARVIS, gain=3000))
    assert not any(g.is_user_speech(b, 16000, pcm_level(b), when=t + 0.02) for b in m)


def test_voce_diversa_passa():
    g, t = calibrated_guard()
    m = blocks(voice(1, 16000, STEFANO, gain=3000))
    heard = [g.is_user_speech(b, 16000, pcm_level(b), when=t + 0.02) for b in m]
    assert sum(heard) >= len(heard) * 0.8


def test_silenzio_non_e_voce():
    g, t = calibrated_guard()
    b = np.zeros(1024, dtype=np.int16)
    assert g.is_user_speech(b, 16000, pcm_level(b), when=t) is False


def test_senza_audio_di_jarvis_tutto_cio_che_si_sente_e_stefano():
    b = blocks(voice(0.2, 16000, STEFANO))[0]
    assert EchoGuard().is_user_speech(b, 16000, pcm_level(b)) is True


def test_audio_di_jarvis_troppo_vecchio_non_spiega_niente():
    g, t = calibrated_guard()
    b = blocks(voice(0.2, 16000, JARVIS, gain=3000))[0]
    assert g.is_user_speech(b, 16000, pcm_level(b), when=t + 2.0) is True


def test_reset_tiene_quello_che_ha_imparato():
    g, _ = calibrated_guard()
    head = g.threshold
    g.reset()
    assert g.threshold == head and not g._hist


def test_livello():
    assert pcm_level(np.zeros(100, dtype=np.int16)) == 0.0
    assert pcm_level(np.array([], dtype=np.int16)) == 0.0
    assert pcm_level(np.full(100, 30000, dtype=np.int16)) == 1.0


# ---------------- rilevatore di voce ----------------

def run_vad(pattern, chunk=FRAME, at0=100.0):
    """pattern: una lettera per fetta da 30 ms, v=voce, s=silenzio. La probabilità è finta."""
    seq = iter(pattern)
    d = SpeechDetector("", prob=lambda f: 1.0 if next(seq) == "v" else 0.0)
    pcm = bytes(len(pattern) * FRAME * 2)
    events, t = [], at0
    for i in range(0, len(pcm), chunk * 2):
        c = pcm[i:i + chunk * 2]
        t += len(c) / 2 / vad_mod.RATE
        events += d.feed(c, t)
    return events


def test_inizio_sulla_prima_fetta_di_voce():
    ev = run_vad("ss" + "vvvv")
    assert ev == [("start", pytest.approx(100.06))]


def test_rumore_breve_non_apre_una_frase():
    assert run_vad("vvs" * 20) == []


def test_fine_dopo_il_silenzio_sull_ultima_fetta_di_voce():
    ev = run_vad("vvvv" + "s" * 30)
    assert ev == [("start", pytest.approx(100.0)), ("end", pytest.approx(100.12))]


def test_pausa_breve_non_chiude():
    assert [k for k, _ in run_vad("vvvv" + "s" * 10 + "vvvv")] == ["start"]


def test_due_frasi():
    assert [k for k, _ in run_vad(("vvvv" + "s" * 30) * 2)] == ["start", "end", "start", "end"]


@pytest.mark.parametrize("chunk", [160, 333, 480, 1000, 1280])
def test_il_taglio_dei_pezzi_non_cambia_i_tempi(chunk):
    ev = run_vad("s" * 10 + "vvvv" + "s" * 30, chunk=chunk)
    assert ev == [("start", pytest.approx(100.3)), ("end", pytest.approx(100.42))]


def piper(text, length_scale=1.0):
    from piper import PiperVoice, SynthesisConfig
    v = PiperVoice.load(str(PAOLA))
    # Senza rumore l'audio è sempre uguale: col rumore "Hey Jarvis" va da 0,35 a 0,98 e il test dipenderebbe dal caso.
    ch = list(v.synthesize(text, syn_config=SynthesisConfig(noise_scale=0.0, noise_w_scale=0.0, length_scale=length_scale)))
    x = np.frombuffer(b"".join(c.audio_int16_bytes for c in ch), dtype=np.int16).astype(np.float32)
    n = int(x.size * 16000 / ch[0].sample_rate)
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.int16)


@needs_models
def test_silero_vero_su_parlato_sintetico():
    sil = np.zeros(16000, dtype=np.int16)
    sp = piper("Riavvia il servizio docker su nodo uno.")
    pcm = np.concatenate([sil, sp, sil, sil]).tobytes()
    d = SpeechDetector(str(OW / "silero_vad.onnx"))
    ev, t = [], 0.0
    for i in range(0, len(pcm), 2560):
        c = pcm[i:i + 2560]
        t += len(c) / 32000
        ev += d.feed(c, t)
    assert [k for k, _ in ev] == ["start", "end"]
    assert 0.9 <= ev[0][1] <= 1.4
    assert abs(ev[1][1] - (1 + sp.size / 16000)) < 0.4


@needs_models
def test_silero_vero_silenzio_e_rumore_non_sono_frasi():
    rng = np.random.default_rng(1)
    pcm = np.concatenate([np.zeros(16000, dtype=np.int16), (rng.normal(0, 40, 32000)).astype(np.int16)]).tobytes()
    d = SpeechDetector(str(OW / "silero_vad.onnx"))
    assert d.feed(pcm, 3.0) == []


# ---------------- wake word ----------------

class FakeModel:
    def __init__(self, scores):
        self.scores, self.frames, self.resets = list(scores), [], 0

    def predict(self, frame):
        self.frames.append(frame.size)
        return {"hey_jarvis": self.scores.pop(0) if self.scores else 0.0}

    def reset(self):
        self.resets += 1


def wake(model, on_detect=lambda: None):
    return WakeWord(on_detect, Path("x"), load=lambda: model)


def wait_frames(model, n):
    for _ in range(300):
        if len(model.frames) >= n:
            return
        threading.Event().wait(0.01)
    raise AssertionError(f"visti {len(model.frames)} fotogrammi su {n}")


def test_sveglia_sopra_soglia_una_volta_sola():
    hit = threading.Event()
    calls = []
    m = FakeModel([0.1, 0.9, 0.9])

    def on():
        calls.append(1)
        hit.set()

    w = wake(m, on)
    assert w.start()
    w.feed(bytes(WAKE_FRAME * 2 * 3))
    assert hit.wait(2)
    w.feed(bytes(WAKE_FRAME))          # mezza fetta: da sola non basta, col resto rimasto sveglierebbe di nuovo
    threading.Event().wait(0.3)
    w.stop()
    assert calls == [1] and m.resets == 1
    assert len(m.frames) == 2          # dopo il rilevamento il resto del pezzo si scarta


def test_sotto_soglia_niente():
    calls = []
    m = FakeModel([0.49, 0.2])
    w = wake(m, lambda: calls.append(1))
    w.start()
    w.feed(bytes(WAKE_FRAME * 2 * 2))
    wait_frames(m, 2)
    w.stop()
    assert calls == []


def test_i_pezzi_si_ricompongono_in_fette_da_1280():
    m = FakeModel([])
    w = wake(m)
    w.start()
    for _ in range(5):
        w.feed(bytes(1024 * 2))        # 5120 campioni = 4 fette
    wait_frames(m, 4)
    w.stop()
    assert m.frames == [WAKE_FRAME] * 4


def test_feed_prima_di_start_e_coda_piena_non_bloccano():
    w = wake(FakeModel([]))
    w.feed(b"\x00\x00")
    assert w._queue.empty()
    w._thread = object()               # thread finto: nessuno svuota la coda
    for _ in range(200):
        w.feed(b"\x00\x00")
    assert w._queue.full()


def test_modello_che_non_si_carica():
    def fail():
        raise OSError("file mancante")
    assert WakeWord(lambda: None, Path("x"), load=fail).start() is False


def test_errore_nella_sveglia_non_ferma_il_thread():
    m = FakeModel([0.9, 0.1, 0.1])
    w = wake(m, lambda: 1 / 0)
    w.start()
    w.feed(bytes(WAKE_FRAME * 2))
    wait_frames(m, 1)
    w.feed(bytes(WAKE_FRAME * 2))
    wait_frames(m, 2)
    w.stop()


def test_stop_e_si_riparte():
    m = FakeModel([])
    w = wake(m)
    w.start()
    w.stop()
    assert w.start()
    w.feed(bytes(WAKE_FRAME * 2))
    wait_frames(m, 1)
    w.stop()


@needs_models
def test_openwakeword_vero_hey_jarvis_si_silenzio_no():
    hits = []
    done = threading.Event()
    w = WakeWord(lambda: (hits.append(1), done.set()), OW)
    assert w.start()
    sil = np.zeros(16000, dtype=np.int16)
    w.feed(np.concatenate([sil, sil]).tobytes())
    threading.Event().wait(0.5)
    assert hits == []
    w.feed(np.concatenate([sil, piper("Hey Jarvis.", length_scale=1.2), sil]).tobytes())  # punteggio 0,88
    assert done.wait(10)
    w.stop()
