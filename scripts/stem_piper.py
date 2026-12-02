"""Draait in Docker vanuit scripts/stem.mjs: spreekt /work/todo.json in naar /out.

De stem "pim" (nl_NL, medium, CC0) komt van Hugging Face (rhasspy/piper-voices)
en blijft in het volume /cache staan. Daarna wordt het een robot (``robot``),
met een vocoder: de klank van de woorden (de omhullende van het spectrum) wordt
op een synthesizertoon gelegd, zoals bij de klassieke robotstemmen.

- carrier: de synthesizertoon. "dik" (twee licht ontstemde zaagtanden en een
  octaaf lager), of "akkoord" (grondtoon, kwint en octaaf);
- melodie: de toon volgt de toonhoogte van de echte stem, maar springt in
  stapjes over een vijftonige toonladder: robotachtig, niet monotoon;
- sisklanken (s, f, t) komen uit de echte stem, anders verstaat een kind er
  niets meer van;
- eventueel een korte galm (blik) en een ringmodulator (trilling).

Welke mix het wordt staat in PRESET (zie PRESETS). Met /work/samples.json in
plaats van todo.json maakt het script van één zin een bestand per preset, om te
kiezen.
"""

import io
import json
import os
import urllib.request
import wave
from pathlib import Path

import lameenc
import numpy as np
from piper import PiperVoice, SynthesisConfig

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/nl/nl_NL/pim/medium/"
NAME = "nl_NL-pim-medium.onnx"
CACHE = Path("/cache")

PRESETS = {
    # Vocoder met een vette, brede zoem op één toon.
    "vocoder-dik": {"f0": 98, "carrier": "dik", "melodie": False, "ring": 0.0, "echo_ms": 0, "echo": 0.0},
    # Vocoder die met de zin mee op en neer stapt: biep-boep-intonatie.
    "vocoder-melodie": {"f0": 110, "carrier": "dik", "melodie": True, "ring": 0.0, "echo_ms": 3, "echo": 0.25},
    # Vocoder op een akkoord: de elektronische muziek-robot.
    "vocoder-akkoord": {"f0": 98, "carrier": "akkoord", "melodie": True, "ring": 0.0, "echo_ms": 0, "echo": 0.0},
}
PRESET = os.environ.get("ROBOT", "vocoder-dik")

N = 1024
HOP = 256
SCALE = [0, 2, 4, 7, 9]  # vijftonig: elke sprong klinkt "goed"


def model():
    for name in (NAME, NAME + ".json"):
        target = CACHE / name
        if not target.exists():
            print(f"downloaden: {name}")
            urllib.request.urlretrieve(BASE + name, target)
    return CACHE / NAME


def _frames(x):
    x = np.pad(x, (0, N + HOP - len(x) % HOP))
    return np.lib.stride_tricks.sliding_window_view(x, N)[::HOP]


def _stft(x):
    return np.fft.rfft(_frames(x) * np.hanning(N), axis=1)


def _istft(spec, length):
    window = np.hanning(N)
    frames = np.fft.irfft(spec, N, axis=1) * window
    out = np.zeros(len(frames) * HOP + N)
    norm = np.zeros_like(out)
    for i, frame in enumerate(frames):
        out[i * HOP : i * HOP + N] += frame
        norm[i * HOP : i * HOP + N] += window**2
    return (out / np.maximum(norm, 1e-3))[:length]


def _envelope(mag, keep=44):
    """Spectrale omhullende (de 'klank') via het cepstrum: hoog/laag, zonder toonhoogte."""
    cep = np.fft.irfft(np.log(mag + 1e-7), axis=1)
    cep[:, keep:-keep] = 0
    return np.exp(np.fft.rfft(cep, axis=1).real)


def _pitch_track(x, rate, base):
    """Per frame de toon voor de carrier: de echte toonhoogte, in stapjes op de
    toonladder rond ``base``. Stemloze stukken houden de vorige toon."""
    frames = _frames(x)
    lo, hi = int(rate / 300), int(rate / 60)
    out, last = [], base
    reference = None
    for frame in frames:
        frame = frame - frame.mean()
        spec = np.fft.rfft(frame, 2 * N)
        ac = np.fft.irfft(np.abs(spec) ** 2)[: N]
        if ac[0] > 1e-4:
            lag = lo + int(np.argmax(ac[lo:hi]))
            if ac[lag] > 0.45 * ac[0]:
                f = rate / lag
                reference = reference or f  # de eerste klinker = de grondtoon
                semis = 12 * np.log2(f / reference) * 0.8
                octave, step = divmod(int(round(semis)), 12)
                note = min(SCALE, key=lambda s: abs(s - step))
                last = base * 2 ** ((12 * octave + note) / 12)
        out.append(last)
    return np.array(out)


def _carrier(length, rate, f0, kind):
    """Synthesizertoon; f0 per sample (array) of vast."""
    f0 = np.broadcast_to(np.asarray(f0, dtype=np.float64), (length,))
    voices = {"dik": [(1.0, 1.0), (1.007, 0.8), (0.5, 0.5)], "akkoord": [(1.0, 1.0), (1.5, 0.7), (2.0, 0.5), (0.5, 0.4)]}[kind]
    out = np.zeros(length)
    for ratio, gain in voices:
        phase = 2 * np.pi * np.cumsum(f0 * ratio) / rate
        top = int(rate / 2 / (f0.max() * ratio))
        for k in range(1, max(top, 2)):
            out += gain * np.sin(k * phase) / k
    return out


def _vocoder(x, rate, p):
    speech = _stft(x)
    if p["melodie"]:
        track = _pitch_track(x, rate, p["f0"])
        f0 = np.repeat(track, HOP)[: len(x)]
        f0 = np.pad(f0, (0, len(x) - len(f0)), mode="edge")
    else:
        f0 = p["f0"]
    carrier = _stft(_carrier(len(x), rate, f0, p["carrier"]))[: len(speech)]
    mag = np.abs(speech)
    voiced = carrier / _envelope(np.abs(carrier)) * _envelope(mag)
    # Sisklanken: veel energie boven 3,5 kHz. Daar de echte stem laten horen,
    # en altijd een snufje van de hoge tonen voor de verstaanbaarheid.
    split = int(3500 / (rate / N))
    high = (mag[:, split:] ** 2).sum(axis=1) / ((mag**2).sum(axis=1) + 1e-9)
    hiss = np.clip((high - 0.2) * 3, 0, 1)[:, None]
    crisp = np.zeros(speech.shape[1])
    crisp[split:] = 0.25
    return _istft((1 - hiss) * voiced + np.maximum(hiss, crisp) * speech, len(x))


def robot(samples, rate, preset=None):
    p = PRESETS[preset or PRESET]
    x = samples.astype(np.float64) / 32768.0
    x = _vocoder(x, rate, p)
    if p["ring"]:
        ring = np.sin(2 * np.pi * 40 * np.arange(len(x)) / rate)
        x = (1 - p["ring"]) * x + p["ring"] * x * ring
    if p["echo"]:
        delay = int(rate * p["echo_ms"] / 1000)
        echoed = x.copy()
        for n in range(1, 4):  # een paar weerkaatsingen: blik
            echoed[delay * n :] += (p["echo"] ** n) * x[: -delay * n]
        x = echoed
    # Allemaal even hard: naar een vaste gemiddelde sterkte, pieken zacht afgerond.
    x *= 0.14 / max(np.sqrt(np.mean(x**2)), 1e-6)
    x = 0.95 * np.tanh(x / 0.95)
    return (x * 32767).astype(np.int16)


def to_mp3(wav_bytes, preset=None):
    with wave.open(io.BytesIO(wav_bytes)) as wav:
        rate, channels, frames = wav.getframerate(), wav.getnchannels(), wav.readframes(wav.getnframes())
    frames = robot(np.frombuffer(frames, dtype=np.int16), rate, preset).tobytes()
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(48)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(channels)
    encoder.set_quality(2)
    return encoder.encode(frames) + encoder.flush()


def speak(voice, text):
    # Iets trager en vlakker van ritme: robotachtiger, en voor kinderen beter te volgen.
    config = SynthesisConfig(length_scale=1.12, noise_scale=0.4, noise_w_scale=0.2)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        voice.synthesize_wav(text, wav, syn_config=config)
    return buffer.getvalue()


def main():
    voice = PiperVoice.load(str(model()))
    samples = Path("/work/samples.json")
    if samples.exists():
        text = json.loads(samples.read_text(encoding="utf-8"))
        audio = speak(voice, text)
        for name in PRESETS:
            Path(f"/out/robot-{name}.mp3").write_bytes(to_mp3(audio, name))
            print(f"proef: robot-{name}.mp3")
        return
    for name, text in json.loads(Path("/work/todo.json").read_text(encoding="utf-8")):
        Path(f"/out/{name}.mp3").write_bytes(to_mp3(speak(voice, text)))
        print(f"klaar: {name}  {text[:60]}")


if __name__ == "__main__":
    main()
