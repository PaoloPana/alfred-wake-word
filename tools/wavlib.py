"""Audio helpers shared by the wake word scripts (needs ffmpeg and numpy)."""

import subprocess
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000  # rustpotter internal sample rate
FRAME = 480  # rustpotter reads frames of 30 ms and drops an incomplete last one
AUDIO_EXTENSIONS = {".ogg", ".oga", ".opus", ".mp3", ".m4a", ".aac", ".mp4", ".flac", ".wav", ".webm"}


def ffmpeg(args, stdin=None):
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"] if stdin is None else [
        "ffmpeg", "-hide_banner", "-loglevel", "error"]
    result = subprocess.run(command + args, input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace").strip())
    return np.frombuffer(result.stdout, dtype="<f4").astype(np.float64)


def load(path):
    """Decodes any audio file to 16 kHz mono float samples."""
    return ffmpeg(["-i", f"file:{path}", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"])


def save(path, samples):
    """Writes a 16 kHz mono 16 bit WAV file."""
    data = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(data.tobytes())


def audio_files(folder):
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS)


def rms(samples):
    return float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0


def db_to_gain(decibel):
    return 10.0 ** (decibel / 20.0)
