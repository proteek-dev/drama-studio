# Models and software Drama Studio uses

The MIT licence in [LICENSE](LICENSE) covers only the code in this repository. No model is part of this repository.
The setup screen downloads the parts below from their makers, onto your computer, under their own licences.

| Part | What it does | Licence |
|---|---|---|
| [MiniMax H3](https://huggingface.co/MiniMaxAI/MiniMax-H3) | Draws the video | [MiniMax H3 Community License](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) |
| [H3, smaller version](https://huggingface.co/Abiray/MiniMax-H3-Pruned-GGUF), [H3 decoders](https://huggingface.co/Comfy-Org/MiniMax-H3) | The H3 files that are downloaded | MiniMax H3 Community License |
| [Qwen3-VL for H3](https://huggingface.co/realrebelai/MiniMax-H3_GGUFs) | Reads the panel and the words | Apache 2.0 for Qwen3-VL. This repackaged file states no licence of its own. |
| [Qwen3.5](https://huggingface.co/Comfy-Org/Qwen3.5) | Reads the pictures you upload and plans from them | Apache 2.0 |
| [Turbo add-on](https://huggingface.co/drbaph/MiniMax-H3-Turbo-Lora-ComfyUI) | Renders in 8 steps | Apache 2.0 |
| [Fight motion add-on](https://huggingface.co/kentskooking/MiniMax-H3-Motion-LoRAs) | Livelier 2D movement | MIT |
| [SeedVR2](https://huggingface.co/Comfy-Org/SeedVR2) | Sharpens clips | Apache 2.0 |
| [Fish Audio S2 Pro](https://huggingface.co/fishaudio/s2-pro), [MLX version](https://huggingface.co/mlx-community/fish-audio-s2-pro-8bit) | Speaks the lines | [Fish Audio Research License](https://huggingface.co/fishaudio/s2-pro/blob/main/LICENSE.md) |
| [Whisper large v3 turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | Writes down what you say to the app | MIT |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI) | Runs the video models | GPL-3.0 |
| [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) | Reads the smaller model files | Apache 2.0 |
| [mlx-audio](https://github.com/Blaizzy/mlx-audio) | Runs the voice model on a Mac. `studio/fish.py`, which runs it on Windows, follows its code. | MIT |
| Dela Gothic One, Zen Kaku Gothic New | The app's lettering, included in `studio/fonts` | [SIL Open Font License](studio/fonts/OFL.txt) |

The Python libraries are listed in [requirements.txt](requirements.txt), each under its own licence.

## Required notices

MiniMax H3 is licensed under the MiniMax H3 Community License Agreement, Copyright © 2026 MiniMax. All Rights Reserved.
Powered by MiniMax H3.

This model is licensed under the Fish Audio Research License, Copyright © 39 AI, INC. All Rights Reserved.
**Built with Fish Audio.**

## Rules for using it

By using Drama Studio you also agree to the makers' rules. In short, and not instead of reading them:

- **Not in the European Union, the United Kingdom, South Korea or the United States.** MiniMax H3 isn't licensed there. That covers the model and everything made with it, including showing the videos.
- **No earning money with the voices.** Fish Audio S2 Pro is for research and non-commercial use.
- **Nothing that harms, deceives or breaks the law**, as set out in the use restrictions of the MiniMax H3 licence. Never anything sexual that involves minors.
- **Only copy a voice with that person's permission.**
- **Say that your videos are made with AI.** The files that Drama Studio saves carry a note about it.

Something harmful made with this app, or a problem with these notices? Open an issue on this repository's Issues page.
