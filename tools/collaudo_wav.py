"""Genera il microfono finto del collaudo. Piper italiano non dice "Hey Jarvis": si scrive com'è pronunciato.

Le due grafie e velocità sono quelle che il modello riconosce a ogni allineamento dei blocchi audio (punteggio ≥ 0,98).
"""
import wave

import numpy as np
from piper import PiperVoice
from piper.config import SynthesisConfig

voice = PiperVoice.load("/opt/jarvis-v2/voices/it_IT-paola-medium.onnx")


def say(text, length=1.0):
    chunks = list(voice.synthesize(text, syn_config=SynthesisConfig(length_scale=length)))
    x = np.frombuffer(b"".join(c.audio_int16_bytes for c in chunks), dtype=np.int16).astype(np.float32)
    n = int(x.size * 16000 / chunks[0].sample_rate)
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.int16)


def quiet(seconds):
    return np.zeros(int(16000 * seconds), dtype=np.int16)


audio = np.concatenate([quiet(10), say("Ei, Giarvis!", 1.25), quiet(1.5), say("Hei Giarvis!", 0.9), quiet(1.0),
                        say("Che ore sono?"), quiet(20)])
with wave.open("/opt/collaudo/hey-jarvis.wav", "wb") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(16000)
    w.writeframes(audio.tobytes())
