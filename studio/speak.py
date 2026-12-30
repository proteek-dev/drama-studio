"""Speaks one line with Fish Audio S2 Pro. The same on a Mac (graphics chip) and on Windows (processor).

python speak.py "[angry] You again!" line1.wav
python speak.py "Hello." line2.wav --voice sample.wav --voice-text "What the sample says"
"""
import argparse
from pathlib import Path

import mlx.core as mx
from mlx_audio.audio_io import write as write_audio
from mlx_audio.tts.utils import load_model
from mlx_audio.utils import load_audio

p = argparse.ArgumentParser()
p.add_argument("text")
p.add_argument("out")
p.add_argument("--voice", help="recording of the voice to use, with that person's permission")
p.add_argument("--voice-text", help="exact words spoken in the recording")
p.add_argument("--model", default=str(Path(__file__).resolve().parent.parent / "voice-model"))
a = p.parse_args()

model = load_model(Path(a.model))
voice = load_audio(a.voice, model.sample_rate) if a.voice else None
parts = list(model.generate(text=a.text, ref_audio=voice, ref_text=a.voice_text))
if not parts:
    raise SystemExit("The voice model returned no sound. Try the line again, or make it a little longer.")
audio = mx.concatenate([r.audio for r in parts])
write_audio(a.out, audio, parts[0].sample_rate)
print(f"{a.out}: {audio.shape[0] / parts[0].sample_rate:.1f}s")
