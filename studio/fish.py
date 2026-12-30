"""Fish Audio S2 Pro in PyTorch, for Windows: on the NVIDIA card if there is one, otherwise (slowly) on the processor.

A Mac uses mlx-audio, which is made for Apple's graphics chips and is far too slow on a PC. This reads the same model
files and follows the code of mlx-audio (https://github.com/Blaizzy/mlx-audio, MIT licence, Copyright (c) 2024 Prince Canuma):
a large network writes the speech as codes (ten of them, 21.5 times a second), and a small one turns codes into sound.
"""
import math
from pathlib import Path

import torch
import torch.nn.functional as F
from safetensors import safe_open
from transformers import AutoTokenizer

RATE = 44100
FRAME = 2048  # sound samples in one step of codes
BOOKS, CODES = 10, 4096  # codes in one step, and how many different ones there are
SEMANTIC = 151678  # the first of the 4096 words that stand for sound
HEADS, KEYS, HEAD = 32, 8, 128
RECENT = 10  # steps to look back, to notice when the voice gets stuck


def rotate(x, turn):
    """Tells the network where each step is. x: [.., steps, heads size], turn: [steps, half of it, 2]"""
    a, b = x.float().unflatten(-1, (-1, 2)).unbind(-1)
    cos, sin = turn.unbind(-1)
    return torch.stack([a * cos - b * sin, b * cos + a * sin], -1).flatten(-2).to(x.dtype)


class Codec:
    """Turns sound into codes, and codes into sound."""

    def __init__(self, file, device):
        self.w = {}
        with safe_open(file, "pt", device=str(device)) as f:
            names = [n for n in f.keys() if not n.endswith("causal_mask")]
            for n in names:
                if n.endswith("weight_v"):
                    v, g = f.get_tensor(n).float(), f.get_tensor(n[:-1] + "g").float()
                    self.w[n[:-2]] = g * v / v.pow(2).sum((1, 2), keepdim=True).sqrt()
                elif not n.endswith("weight_g"):
                    self.w[n] = f.get_tensor(n).float()

    def conv(self, x, name, stride=1, dilation=1, groups=1):
        w = self.w[name + ".weight"]
        size = (w.shape[-1] - 1) * dilation + 1
        pad = size - stride
        steps = math.ceil((x.shape[-1] - size + pad) / stride + 1)
        extra = max(0, (steps - 1) * stride + size - pad - x.shape[-1])
        return F.conv1d(F.pad(x, (pad, extra)), w, self.w[name + ".bias"], stride, 0, dilation, groups)

    def widen(self, x, name, stride):
        w = self.w[name + ".weight"]
        return F.conv_transpose1d(x, w, self.w[name + ".bias"], stride)[..., : x.shape[-1] * stride]

    def snake(self, x, name):
        a = self.w[name + ".alpha"]
        return x + torch.sin(a * x).pow(2) / (a + 1e-9)

    def residual(self, x, name, dilation):
        y = self.conv(self.snake(x, f"{name}.block.0"), f"{name}.block.1", dilation=dilation)
        return x + self.conv(self.snake(y, f"{name}.block.2"), f"{name}.block.3")

    def smooth(self, x, name):
        y = self.conv(x, f"{name}.dwconv.conv", groups=x.shape[1]).transpose(1, 2)
        y = F.layer_norm(y, y.shape[-1:], self.w[f"{name}.norm.weight"], self.w[f"{name}.norm.bias"], 1e-6)
        y = F.gelu(F.linear(y, self.w[f"{name}.pwconv1.weight"], self.w[f"{name}.pwconv1.bias"]))
        y = F.linear(y, self.w[f"{name}.pwconv2.weight"], self.w[f"{name}.pwconv2.bias"]) * self.w[f"{name}.gamma"]
        return x + y.transpose(1, 2)

    def norm(self, x, name):
        return x * torch.rsqrt(x.pow(2).mean(-1, keepdim=True) + 1e-5) * self.w[name + ".weight"]

    def attend(self, x, name, layers, window):
        x = x.transpose(1, 2)
        n = x.shape[1]
        at = torch.arange(n, device=x.device)
        back = at[:, None] - at[None, :]
        mask = (back >= 0) & (back < window)
        turn = self.w[name + ".freqs_cis"][:n]
        for i in range(layers):
            p = f"{name}.layers.{i}"
            q, k, v = F.linear(self.norm(x, p + ".attention_norm"), self.w[p + ".attention.wqkv.weight"]).unflatten(-1, (3, -1, 64)).permute(2, 0, 3, 1, 4)
            y = F.scaled_dot_product_attention(rotate(q, turn), rotate(k, turn), v, mask).transpose(1, 2).flatten(2)
            x = x + F.linear(y, self.w[p + ".attention.wo.weight"]) * self.w[p + ".attention_layer_scale.gamma"]
            y, f = self.norm(x, p + ".ffn_norm"), p + ".feed_forward."
            y = F.linear(F.silu(F.linear(y, self.w[f + "w1.weight"])) * F.linear(y, self.w[f + "w3.weight"]), self.w[f + "w2.weight"])
            x = x + y * self.w[p + ".ffn_layer_scale.gamma"]
        return self.norm(x, name + ".norm").transpose(1, 2)

    def books(self):
        return ["quantizer.semantic_quantizer.quantizers.0"] + [f"quantizer.quantizer.quantizers.{i}" for i in range(BOOKS - 1)]

    def meaning(self, codes, name):
        w = self.w[name + ".codebook.weight"]
        return F.conv1d(w[codes.clamp(0, len(w) - 1)].T[None], self.w[name + ".out_proj.weight"], self.w[name + ".out_proj.bias"])

    def encode(self, sound):
        """sound: [samples] -> codes: [10, steps]"""
        x = F.pad(sound, (0, -len(sound) % FRAME))[None, None]
        x = self.conv(x, "encoder.block.0")
        for i, stride in enumerate((2, 4, 8, 8), 1):
            p = f"encoder.block.{i}.block"
            for k, dilation in enumerate((1, 3, 9)):
                x = self.residual(x, f"{p}.{k}", dilation)
            x = self.conv(self.snake(x, p + ".3"), p + ".4", stride)
        x = self.attend(x, "encoder.block.4.block.5", 4, 512)
        x = self.conv(self.snake(x, "encoder.block.5"), "encoder.block.6")
        for i in range(2):
            x = self.smooth(self.conv(x, f"quantizer.downsample.{i}.0.conv", 2), f"quantizer.downsample.{i}.1")
        x = self.attend(x, "quantizer.pre_module", 8, 128)
        out = []
        for name in self.books():
            y = F.conv1d(x, self.w[name + ".in_proj.weight"], self.w[name + ".in_proj.bias"])[0].T
            out.append((F.normalize(y) @ F.normalize(self.w[name + ".codebook.weight"]).T).argmax(-1))
            x = x - self.meaning(out[-1], name)
        return torch.stack(out)

    def decode(self, codes):
        """codes: [10, steps] -> sound: [samples]"""
        x = sum(self.meaning(c, name) for c, name in zip(codes, self.books()))
        x = self.attend(x, "quantizer.post_module", 8, 128)
        for i in range(2):
            x = self.smooth(self.widen(x, f"quantizer.upsample.{i}.0.conv", 2), f"quantizer.upsample.{i}.1")
        x = self.conv(x, "decoder.model.0")
        for i, stride in enumerate((8, 8, 4, 2), 1):
            p = f"decoder.model.{i}.block"
            x = self.widen(self.snake(x, p + ".0"), p + ".1", stride)
            for k, dilation in enumerate((1, 3, 9), 2):
                x = self.residual(x, f"{p}.{k}", dilation)
        return torch.tanh(self.conv(self.snake(x, "decoder.model.5"), "decoder.model.6"))[0, 0]


class Weight:
    """A table of numbers, stored in 8 bits each. small=True keeps it that way and unpacks it each time it is used."""

    def __init__(self, f, name, small=True):
        self.q, self.scale, self.zero = f.get_tensor(name + ".weight").view(torch.uint8), f.get_tensor(name + ".scales"), f.get_tensor(name + ".biases")
        self.full = None if small else self.rows(slice(None))
        if not small:
            self.q = self.scale = self.zero = None

    def rows(self, which):
        q, s, z = self.q[which], self.scale[which], self.zero[which]
        return (q.unflatten(-1, (-1, 64)).float() * s.float()[..., None] + z.float()[..., None]).flatten(-2).bfloat16()

    def __call__(self, x):
        w = self.rows(slice(None)) if self.full is None else self.full
        return F.linear(x.to(self.kind(x)), w.to(self.kind(x)))

    @staticmethod
    def kind(x):  # processors are quick with 32-bit numbers, graphics cards with 16-bit ones
        return torch.float32 if x.device.type == "cpu" else torch.bfloat16


class Layers:
    """A stack of attention layers that remembers what it has already read."""

    def __init__(self, f, name, count, small, last):
        self.last = last  # the longest text it will see
        self.parts, self.norms = [], {}
        for i in range(count):
            p = f"{name}.{i}."
            self.parts.append({k: Weight(f, p + k, small) for k in ("attention.wqkv", "attention.wo", "feed_forward.w1", "feed_forward.w2", "feed_forward.w3")})
            for k in ("attention_norm", "ffn_norm", "attention.q_norm", "attention.k_norm"):
                if p + k + ".weight" in f.keys():
                    self.norms[i, k] = f.get_tensor(p + k + ".weight")
        device = self.norms[0, "ffn_norm"].device
        angle = torch.arange(last, device=device).float()[:, None] / 1e6 ** (torch.arange(0, HEAD, 2, device=device).float() / HEAD)
        self.turn = torch.stack([angle.cos(), angle.sin()], -1).bfloat16().float()  # rounded as in the original
        self.memory = [None] * count
        self.at = 0

    def forget(self):
        self.at = 0

    def norm(self, x, i, k):
        w = self.norms.get((i, k))
        return x if w is None else rms(x, w)

    def __call__(self, x):
        n, start = x.shape[1], self.at
        end = start + n
        for i, part in enumerate(self.parts):
            q, k, v = part["attention.wqkv"](self.norm(x, i, "attention_norm")).split([HEADS * HEAD, KEYS * HEAD, KEYS * HEAD], -1)
            q, k, v = (t.unflatten(-1, (-1, HEAD)).transpose(1, 2) for t in (q, k, v))
            q, k = rotate(self.norm(q, i, "attention.q_norm"), self.turn[start:end]), rotate(self.norm(k, i, "attention.k_norm"), self.turn[start:end])
            if self.memory[i] is None:
                self.memory[i] = torch.zeros(2, 1, KEYS, self.last, HEAD, dtype=k.dtype, device=k.device)
            m = self.memory[i]
            m[0, :, :, start:end], m[1, :, :, start:end] = k, v
            k, v = (t[:, :, :end].repeat_interleave(HEADS // KEYS, 1) for t in m)
            y = F.scaled_dot_product_attention(q, k, v, is_causal=n > 1)
            x = x + part["attention.wo"](y.transpose(1, 2).flatten(2))
            y = self.norm(x, i, "ffn_norm")
            x = x + part["feed_forward.w2"](F.silu(part["feed_forward.w1"](y)) * part["feed_forward.w3"](y))
        self.at = end
        return x


def rms(x, w):
    y = x.float()
    return (y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + 1e-6) * w.float()).to(x.dtype)


def pick(logits, temperature=0.7, top_p=0.7, top_k=30):
    """Draws one of the likeliest codes at random, so that a voice isn't monotonous."""
    best, which = logits.float().topk(top_k)
    share = torch.softmax(logits.float(), -1).gather(-1, which).cumsum(-1) > top_p
    share[..., 0] = False
    return which.gather(-1, torch.multinomial(torch.softmax(best.masked_fill(share, -math.inf) / temperature, -1), 1))[..., 0]


class Writer:
    """The large network: reads the text (and a voice to copy) and writes the speech as codes."""

    def __init__(self, folder, device, small):
        self.words = AutoTokenizer.from_pretrained(folder)
        self.stop = self.words.convert_tokens_to_ids("<|im_end|>")
        self.device, self.file, self.small = device, Path(folder) / "model.safetensors", small
        with safe_open(self.file, "pt", device=str(device)) as f:
            self.table, self.sounds = Weight(f, "model.embeddings"), Weight(f, "model.codebook_embeddings")
            self.fast_table, self.fast_out = Weight(f, "model.fast_embeddings", False), Weight(f, "model.fast_output", False)
            self.fast_norm, self.last_norm = f.get_tensor("model.fast_norm.weight"), f.get_tensor("model.norm.weight")
            self.slow = Layers(f, "model.layers", 36, small, 32768)
            self.fast = Layers(f, "model.fast_layers", 4, False, BOOKS)  # small, and used ten times as often
        self.endings = self.table.rows(torch.tensor([self.stop, *range(SEMANTIC, SEMANTIC + CODES)], device=device))  # the only words it may say
        self.shift = torch.arange(BOOKS, device=device) * CODES

    def prompt(self, text, voice=None, voice_text=""):
        """What the network reads first: [11, steps], the words and, where there is sound, its ten codes."""
        say = lambda t: torch.tensor(self.words.encode(t, add_special_tokens=False), device=self.device)
        rows = []
        add = lambda t, codes=None: rows.append(torch.cat([t[None], torch.zeros(BOOKS, len(t), dtype=torch.long, device=self.device) if codes is None else codes]))
        add(say("<|im_start|>system\n"))
        if voice is None:
            add(say("convert the provided text to speech"))
        else:
            add(say("convert the provided text to speech reference to the following:\n\nText:\n"))
            add(say(voice_text if "<|speaker:" in voice_text else f"<|speaker:0|>{voice_text}"))
            add(say("\n\nSpeech:\n"))
            add(voice[0] + SEMANTIC, voice)
        add(say("<|im_end|>\n"))
        add(say("<|im_start|>user\n"))
        add(say(text))
        add(say("<|im_end|>\n"))
        add(say("<|im_start|>assistant\n<|voice|>"))
        return torch.cat(rows, 1)

    def embed(self, rows):
        words, codes = rows[0], rows[1:]
        x = self.table.rows(words)
        heard = (words >= SEMANTIC) & (words < SEMANTIC + CODES)
        y = self.sounds.rows((codes + self.shift[:, None]).flatten()).unflatten(0, codes.shape).float().sum(0).bfloat16()
        x = torch.where(heard[:, None], (x + y) / math.sqrt(BOOKS + 1), x)
        return x[None].to(Weight.kind(x))

    def read(self, rows):
        """-> what the network is thinking, and how much it likes each word it may say next"""
        x = rms(self.slow(self.embed(rows)), self.last_norm)[:, -1:]
        return x, F.linear(x, self.endings.to(x.dtype))[0, -1]

    def step(self, x):
        return F.linear(rms(self.fast(x), self.fast_norm), self.fast_out.full.to(x.dtype))[0, -1]

    def write(self, text, voice=None, voice_text="", choose=pick, most=1024):
        """-> codes: [10, steps]"""
        rows = self.prompt(text, voice, voice_text)
        longest = min(most, max(32, len(self.words.encode(text, add_special_tokens=False)) * 12))
        self.slow.last, self.slow.memory = rows.shape[1] + longest, [None] * len(self.slow.memory)
        self.slow.forget()
        out, recent = [], []
        for _ in range(longest):
            x, likes = self.read(rows)
            word = int(choose(likes))
            if word in recent:  # stuck on one sound: be more adventurous
                word = int(choose(likes, 1.0, 0.9))
            if word == 0:
                break
            recent = [*recent, word][-RECENT:]
            codes = [torch.tensor(word - 1, device=self.device)]
            self.fast.forget()
            self.step(x)
            for _ in range(BOOKS - 1):
                codes.append(choose(self.step(self.fast_table.full[codes[-1]][None, None].to(x.dtype))))
            out.append(torch.stack(codes))
            rows = torch.cat([out[-1][:1] + SEMANTIC, out[-1]])[:, None]
        if not out:
            raise SystemExit("The voice model returned no sound. Try the line again, or make it a little longer.")
        return torch.stack(out, 1)


def room(device):
    """Free memory in bytes, on the card or in the computer."""
    if device.type == "cuda":
        return torch.cuda.mem_get_info()[0]
    import psutil
    return psutil.virtual_memory().available


def best_device():
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


@torch.inference_mode()
def speak(text, folder, voice=None, voice_text="", device=None):
    """-> sound as [samples] at RATE. voice: a recording to copy, as [samples] at RATE."""
    device = torch.device(device) if device else best_device()
    codec = Path(folder) / "codec.safetensors"
    heard = None if voice is None else Codec(codec, device).encode(torch.as_tensor(voice).to(device))
    empty(device)
    small = room(device) < 10.5e9  # it takes 8.5 GB unpacked, and half of that packed, but then it is slower
    codes = None
    while codes is None:
        try:
            codes = Writer(folder, device, small).write(text, heard, voice_text)
        except torch.OutOfMemoryError:
            if small:
                raise
            small = True
        empty(device)
    return Codec(codec, device).decode(codes).float().cpu().numpy()


def empty(device):
    if device.type == "cuda":
        torch.cuda.empty_cache()
