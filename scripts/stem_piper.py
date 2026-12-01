"""Draait in Docker vanuit scripts/stem.mjs: spreekt /work/todo.json in naar /out.

De stem "pim" (nl_NL, medium, CC0) komt van Hugging Face (rhasspy/piper-voices)
en blijft in het volume /cache staan.
"""

import io
import json
import urllib.request
import wave
from pathlib import Path

import lameenc
from piper import PiperVoice, SynthesisConfig

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/nl/nl_NL/pim/medium/"
NAME = "nl_NL-pim-medium.onnx"
CACHE = Path("/cache")


def model():
    for name in (NAME, NAME + ".json"):
        target = CACHE / name
        if not target.exists():
            print(f"downloaden: {name}")
            urllib.request.urlretrieve(BASE + name, target)
    return CACHE / NAME


def to_mp3(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes)) as wav:
        rate, channels, frames = wav.getframerate(), wav.getnchannels(), wav.readframes(wav.getnframes())
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(48)
    encoder.set_in_sample_rate(rate)
    encoder.set_channels(channels)
    encoder.set_quality(2)
    return encoder.encode(frames) + encoder.flush()


def main():
    voice = PiperVoice.load(str(model()))
    config = SynthesisConfig(length_scale=1.05, noise_scale=0.5, noise_w_scale=0.333)
    for name, text in json.loads(Path("/work/todo.json").read_text(encoding="utf-8")):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            voice.synthesize_wav(text, wav, syn_config=config)
        Path(f"/out/{name}.mp3").write_bytes(to_mp3(buffer.getvalue()))
        print(f"klaar: {name}  {text[:60]}")


if __name__ == "__main__":
    main()
