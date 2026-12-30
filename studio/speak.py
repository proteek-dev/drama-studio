"""Speaks one line with Fish Audio S2 Pro: on a Mac with mlx-audio, on Windows with fish.py. Both read the same model files.

python speak.py "[angry] You again!" line1.wav
python speak.py "Hello." line2.wav --voice sample.wav --voice-text "What the sample says"
"""
import argparse
import os
import sys
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("text")
p.add_argument("out")
p.add_argument("--voice", help="recording of the voice to use, with that person's permission")
p.add_argument("--voice-text", help="exact words spoken in the recording")
p.add_argument("--model", default=str(Path(__file__).resolve().parent.parent / "voice-model"))
a = p.parse_args()

if sys.platform == "darwin" and os.environ.get("STUDIO_VOICE") != "torch":  # that setting is for testing the Windows way on a Mac
    import mlx.core as mx
    from mlx_audio.audio_io import write as write_audio
    from mlx_audio.tts.utils import load_model
    from mlx_audio.utils import load_audio

    model = load_model(Path(a.model))
    voice = load_audio(a.voice, model.sample_rate) if a.voice else None
    parts = list(model.generate(text=a.text, ref_audio=voice, ref_text=a.voice_text))
    if not parts:
        raise SystemExit("The voice model returned no sound. Try the line again, or make it a little longer.")
    audio, rate = mx.concatenate([r.audio for r in parts]), parts[0].sample_rate
    write_audio(a.out, audio, rate)
else:
    import wave

    import av
    import numpy as np

    import fish

    voice, rate = None, fish.RATE
    if a.voice:
        with av.open(a.voice) as f:
            to = av.AudioResampler("fltp", "mono", rate)
            voice = np.concatenate([x.to_ndarray()[0] for frame in [*f.decode(audio=0), None] for x in to.resample(frame)])
    audio = fish.speak(a.text, a.model, voice, a.voice_text or "")
    with wave.open(a.out, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", ""))
        f.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
print(f"{a.out}: {audio.shape[0] / rate:.1f}s")
