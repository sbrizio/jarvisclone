# Adattato da Mark LV di FatihMakes (github.com/FatihMakes/Mark-LV), CC BY-NC 4.0, commit 4d4035c
# (core/wake_word.py). Modifiche: niente pip install né download a runtime, modelli da file locali, audio in bytes,
# fette da 1280 campioni e reset dopo il rilevamento (come il v1).
""""Hey Jarvis" in locale, in un thread suo: feed() non aspetta mai. Mentre Jarvis dorme l'audio arriva solo qui."""
import logging
import queue
import threading
from pathlib import Path
from typing import Callable

import numpy as np

FRAME = 1280           # campioni: 80 ms a 16 kHz, quelli che openWakeWord si aspetta
THRESHOLD = 0.5

log = logging.getLogger("jarvis.wake")


class WakeWord:
    def __init__(self, on_detect: Callable[[], None], models_dir: Path, threshold: float = THRESHOLD,
                 load: Callable[[], object] | None = None) -> None:
        self._on_detect = on_detect
        self._dir = Path(models_dir)
        self._threshold = threshold
        self._load = load or self._load_model
        self._queue: queue.Queue = queue.Queue(maxsize=50)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._model = None

    def _load_model(self):
        from openwakeword.model import Model
        return Model(wakeword_models=[str(self._dir / "hey_jarvis_v0.1.onnx")], inference_framework="onnx",
                     melspec_model_path=str(self._dir / "melspectrogram.onnx"),
                     embedding_model_path=str(self._dir / "embedding_model.onnx"))

    def start(self) -> bool:
        """False se il modello non si carica: resta il pulsante "Parla ora"."""
        if self._thread:
            return True
        try:
            self._model = self._load()
        except Exception as e:
            log.error("wake word non disponibile: %s", e)
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="wake-word")
        self._thread.start()
        return True

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        self._stop.set()
        if thread:
            thread.join(timeout=2)
        self._drain()

    def feed(self, pcm: bytes) -> None:
        """Audio 16 kHz, 16 bit, mono. Se la coda è piena il pezzo si perde: meglio che fermare il microfono."""
        if self._thread:
            try:
                self._queue.put_nowait(pcm)
            except queue.Full:
                pass

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def _loop(self) -> None:
        rest = b""
        size = FRAME * 2
        while not self._stop.is_set():
            try:
                rest += self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            while len(rest) >= size:
                frame, rest = np.frombuffer(rest[:size], dtype=np.int16), rest[size:]
                try:
                    scores = self._model.predict(frame)
                except Exception as e:
                    log.error("wake word: %s", e)
                    continue
                if scores and max(scores.values()) >= self._threshold:
                    self._model.reset()
                    self._drain()       # niente doppio rilevamento sulla stessa frase
                    rest = b""
                    try:
                        self._on_detect()
                    except Exception as e:
                        log.error("wake word, on_detect: %s", e)
                    break
