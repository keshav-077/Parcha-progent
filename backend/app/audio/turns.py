"""When is somebody speaking, and for how long has it been quiet? A small model on this server (Silero) hears speech, so a
fan or traffic does not count, and neither does talk further away in the room.

It does not decide whether the sentence is over. The voice model does, from the meaning, while the quiet lasts: see talk.py.
Tried and left out: Smart Turn v3.2, which judges by tone. On our recordings it could not tell a pause from an end
(0.67 against 0.65 in English), see benchmarks/turns.py.
"""
import logging
import os
from functools import lru_cache
from pathlib import Path

import numpy as np

log = logging.getLogger("parcha.turns")
MODEL = Path(__file__).parent / "models" / "silero_vad.onnx"
RATE, CHUNK, BEFORE = 16_000, 512, 64  # it hears 32 ms at a time, with 4 ms of what came before
STEP = CHUNK / RATE
LEAST = 0.2  # seconds of speech that count as something said
FAR = 0.22  # speech this much quieter than the speaker's own belongs to somebody further away


@lru_cache
def _session():
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"  # before loading: otherwise it reports its use to Microsoft at once
    import onnxruntime as ort
    ort.disable_telemetry_events()
    how = ort.SessionOptions()
    how.intra_op_num_threads = how.inter_op_num_threads = 1
    how.log_severity_level = 3
    return ort.InferenceSession(str(MODEL), sess_options=how, providers=["CPUExecutionProvider"])


@lru_cache
def available() -> bool:
    """False: the page's own timer decides, as before."""
    try:
        _session()
    except Exception as exc:  # noqa: BLE001 - without it the assistant is slower, not gone
        log.warning("speech detector unavailable: %s", type(exc).__name__)
        return False
    return True


class Ear:
    """Fed with sound as it arrives."""

    def __init__(self):
        self.rest = np.zeros(0, np.float32)
        self.state, self.context = np.zeros((2, 1, 128), np.float32), np.zeros(BEFORE, np.float32)
        self.loud: list[float] = []
        self.reset()

    def reset(self) -> None:
        """A new turn: what was said before does not count."""
        self.spoken = 0.0  # seconds of speech in this turn
        self.quiet = 0.0  # seconds since the last of it
        self.speaking = False
        self.starts = 0  # how often speech began or went on

    def feed(self, pcm: bytes) -> bool:
        """True when somebody starts to speak, or goes on after a pause."""
        self.rest = np.concatenate([self.rest, np.frombuffer(pcm, "<i2").astype(np.float32) / 32768])
        began = False
        while len(self.rest) >= CHUNK:
            piece, self.rest = self.rest[:CHUNK], self.rest[CHUNK:]
            p, self.state = _session().run(None, {"input": np.concatenate([self.context, piece])[None], "state": self.state, "sr": np.array(RATE, np.int64)})
            self.context = piece[-BEFORE:]
            level = float(np.sqrt(np.mean(piece**2)))
            near = len(self.loud) < 8 or level > FAR * float(np.percentile(self.loud, 75))
            if float(p[0, 0]) > (0.35 if self.speaking else 0.5) and near:
                self.loud = [*self.loud[-150:], level]
                self.run = self.run + 1 if self.quiet == 0 else 1
                self.spoken += STEP
                self.quiet = 0.0
                if not self.speaking and self.run >= 3:  # a tenth of a second: a word, not a click
                    self.speaking, began = True, True
                    self.starts += 1
            else:
                self.quiet += STEP
                if self.quiet > 0.2:
                    self.speaking = False
                    if self.spoken < LEAST and self.quiet > 0.5:
                        self.spoken = 0.0
        return began

    run = 0
