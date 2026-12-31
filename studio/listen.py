"""Writes down what is said, with Whisper, on this computer. Stays open for a while, so that the next words don't have to wait for the model.

For each recording it reads one line of JSON, {"bytes": 64000, "language": "en", "hints": "Rin, Kai"}, then that many bytes of sound
(16-bit, one channel, 16000 a second), and answers with one line of JSON: {"text": "Open shot three."}
"""
import json
import os
import re
import sys
import zlib
from pathlib import Path

import numpy as np
import torch
from transformers import AutoTokenizer, WhisperFeatureExtractor, WhisperForConditionalGeneration
from transformers.utils import logging

RATE = 16000
MODEL = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "speech-model"


def device():
    return "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"


class Ear:
    def __init__(self):
        self.on = device()
        self.kind = torch.float32 if self.on == "cpu" else torch.float16
        self.words = AutoTokenizer.from_pretrained(MODEL)
        self.sound = WhisperFeatureExtractor.from_pretrained(MODEL)
        self.model = WhisperForConditionalGeneration.from_pretrained(MODEL, dtype=self.kind).to(self.on).eval()

    def hear(self, sound, language=None, hints=""):
        """Now and then Whisper gets stuck and writes the same words over and over, more often with hints. Then it listens again without them, and with some chance in its choice of words."""
        for hints, chance in ((hints, 0), ("", 0), ("", 0.4), ("", 0.8)):
            text = self.once(sound, language, hints, chance)
            if not stuck(text):
                return text
        return ""

    @torch.inference_mode()
    def once(self, sound, language, hints, chance):
        x = self.sound(sound, sampling_rate=RATE, return_tensors="pt", return_attention_mask=True)
        prompt = self.words.get_prompt_ids(hints, return_tensors="pt").to(self.on)[-200:] if hints else None  # names and words it is likely to hear
        out = self.model.generate(x.input_features.to(self.on, self.kind), attention_mask=x.attention_mask.to(self.on), task="transcribe", language=language or None, max_new_tokens=440 - (0 if prompt is None else len(prompt)),
                                  **({"do_sample": True, "temperature": chance} if chance else {}), **({} if prompt is None else {"prompt_ids": prompt}))[0]
        n = 0 if prompt is None else len(prompt)
        return self.words.decode(out[n:] if n and out[:n].tolist() == prompt.tolist() else out, skip_special_tokens=True).strip()

    def write(self, sound, language=None, hints=""):
        return " ".join(t for part in parts(sound) if spoken(part) and (t := self.hear(part, language, hints)))


def stuck(text):
    """Whether the same words come again and again: such a text packs down to much less than speech does."""
    raw = text.encode()
    return len(raw) > 80 and len(raw) / len(zlib.compress(raw)) > 2.4 * (1.5 if len(raw) > 1.5 * len(text) else 1)  # letters of other scripts take two or three bytes and pack better


def loudness(sound, step=RATE // 50):
    """How loud each fiftieth of a second is."""
    n = len(sound) // step
    return np.sqrt((sound[: n * step].reshape(n, step) ** 2).mean(1)) if n else np.zeros(1)


def spoken(sound):
    """Whether anybody speaks. Given silence or a steady hum, Whisper makes words up."""
    loud = loudness(sound)
    top, low = np.percentile(loud, 95), np.percentile(loud, 10)
    return bool(top > 0.003 and (top > 2.5 * low or top > 0.05))


def parts(sound, most=28, least=15):
    """Whisper hears half a minute at a time, so longer recordings are cut where it is quietest."""
    while len(sound) > most * RATE:
        loud = np.convolve(loudness(sound[least * RATE: most * RATE]), np.ones(15) / 15, "same")
        at = least * RATE + int(loud[8:-8].argmin() + 8) * (RATE // 50)
        yield sound[:at]
        sound = sound[at:]
    yield sound


def main():
    answers = os.fdopen(os.dup(1), "w", encoding="utf-8")  # only answers go here: anything a library prints goes to the log
    os.dup2(2, 1)
    logging.set_verbosity_error()
    logging.disable_progress_bar()
    say = lambda x: (answers.write(json.dumps(x) + "\n"), answers.flush())
    ear = Ear()
    ear.hear(np.zeros(RATE, np.float32), "en")  # the first time is slow, so it is done before anyone speaks
    say({"ready": ear.on})
    while line := sys.stdin.buffer.readline():
        ask = json.loads(line)
        sound = np.frombuffer(sys.stdin.buffer.read(ask["bytes"]), "<i2").astype(np.float32) / 32768
        try:
            say({"text": re.sub(r"\s+", " ", ear.write(sound, ask.get("language"), ask.get("hints") or "")).strip()})
        except Exception as e:  # one recording that can't be read must not end it
            say({"error": f"{type(e).__name__}: {e}"[:300]})


if __name__ == "__main__":
    main()
