"""Rilevatore di voce locale sul microfono: dice quando inizia e finisce una frase di Stefano (Silero, via openWakeWord).

Serve alla linea del tempo (regola del "confermo") e alla riserva (fine del turno). L'inizio è l'istante del PRIMO
pezzo di voce, non quello in cui il rilevatore se ne convince: un inizio in anticipo può solo far rifiutare una
conferma, uno in ritardo potrebbe farne accettare una iniziata mentre Jarvis parlava.
"""
from typing import Callable

import numpy as np

RATE = 16000
FRAME = 480            # campioni: 30 ms
FRAME_S = FRAME / RATE
THRESHOLD = 0.5
MIN_VOICED = 3         # fette di voce di fila per aprire una frase: un colpo di tosse corto non basta
END_SILENCE = 0.7      # secondi senza voce che chiudono la frase


class SpeechDetector:
    def __init__(self, model_path: str, prob: Callable[[np.ndarray], float] | None = None) -> None:
        if prob is None:
            from openwakeword.vad import VAD
            prob = VAD(model_path=model_path).predict
        self._prob = prob
        self._rest = b""
        self.speaking = False
        self._run = 0                 # fette di voce di fila
        self._first = 0.0             # istante della prima fetta di voce della serie
        self._last_voice = 0.0        # fine dell'ultima fetta di voce

    def feed(self, pcm: bytes, at: float) -> list[tuple[str, float]]:
        """pcm: audio 16 kHz, 16 bit, mono, la cui fine è all'istante `at`. Restituisce eventi ("start"|"end", istante)."""
        data = self._rest + pcm
        size = FRAME * 2
        n = len(data) // size
        self._rest = data[n * size:]
        t = at - (len(data) // 2) / RATE            # inizio di data
        events = []
        for i in range(n):
            frame = np.frombuffer(data, dtype=np.int16, count=FRAME, offset=i * size)
            start, end = t + i * FRAME_S, t + (i + 1) * FRAME_S
            if self._prob(frame) >= THRESHOLD:
                if self._run == 0:
                    self._first = start
                self._run += 1
                self._last_voice = end
                if not self.speaking and self._run >= MIN_VOICED:
                    self.speaking = True
                    events.append(("start", self._first))
            else:
                self._run = 0
                if self.speaking and end - self._last_voice >= END_SILENCE:
                    self.speaking = False
                    events.append(("end", self._last_voice))
        return events
