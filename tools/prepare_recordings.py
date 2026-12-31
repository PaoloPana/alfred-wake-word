#!/usr/bin/env python3
"""Converts recordings (e.g. Telegram voice messages) to WAV samples valid for rustpotter.

Every recording is decoded to 16 kHz mono 16 bit, trimmed around the voice and normalized.
A recording with several repetitions of the wake word, separated by a pause, gives one sample each.

The pauses can be saved too: they are the real background noise of the microphone.

    tools/prepare_recordings.py recordings/raw recordings/clean --noise recordings/noise
"""

import argparse
import re
import sys
from pathlib import Path

import numpy as np

from wavlib import SAMPLE_RATE, audio_files, db_to_gain, load, save

HOP = SAMPLE_RATE // 100  # 10 ms


def find_utterances(samples, max_gap_ms):
    """Returns the (start, end) sample ranges containing voice."""
    count = len(samples) // HOP
    if count == 0:
        return []
    # the DC offset and the rumble must not count as voice: the difference is a cheap high-pass
    filtered = np.diff(samples, prepend=samples[0])
    frames = filtered[:count * HOP].reshape(count, HOP)
    levels = 20 * np.log10(np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-7)
    levels = np.convolve(np.pad(levels, 1, mode="edge"), np.ones(3) / 3, mode="valid")
    peak = levels.max()
    if peak < -80:
        return []
    threshold = np.clip(np.percentile(levels, 10) + 10, peak - 40, peak - 20)
    ranges = []
    for index in np.flatnonzero(levels > threshold):
        if ranges and (index - ranges[-1][1]) * 10 <= max_gap_ms:
            ranges[-1][1] = index + 1
        else:
            ranges.append([index, index + 1])
    return [(start * HOP, end * HOP) for start, end in ranges]


def pauses(samples, ranges, margin=SAMPLE_RATE // 5):
    """Returns the audio between the given ranges, without the margin next to the voice."""
    starts = [0] + [end + margin for _, end in ranges]
    ends = [start - margin for start, _ in ranges] + [len(samples)]
    parts = [samples[start:end] for start, end in zip(starts, ends) if end - start >= SAMPLE_RATE // 5]
    return np.concatenate(parts) if parts else np.zeros(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path, help="folder with the original recordings")
    parser.add_argument("output", type=Path, help="folder for the WAV samples")
    parser.add_argument("--noise", type=Path, help="folder where the pauses are saved as background noise")
    parser.add_argument("--min-ms", type=int, default=400, help="discard shorter sounds (default: %(default)s)")
    parser.add_argument("--max-ms", type=int, default=2000, help="discard longer sounds (default: %(default)s)")
    parser.add_argument("--max-gap-ms", type=int, default=350,
                        help="longest pause inside a wake word (default: %(default)s)")
    parser.add_argument("--pad-ms", type=int, default=80, help="audio kept around the voice (default: %(default)s)")
    parser.add_argument("--peak-db", type=float, default=-3.0, help="peak level in dBFS (default: %(default)s)")
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    pad = args.pad_ms * SAMPLE_RATE // 1000
    created = 0
    failed = False
    names = set()
    for path in audio_files(args.input):
        try:
            samples = load(path)
        except RuntimeError as err:
            print(f"{path.name}: ERROR {err}", file=sys.stderr)
            failed = True
            continue
        # "[" and "]" delimit the labels of rustpotter, "__" the repetition number
        base = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9-]", "_", path.stem)).strip("_") or "recording"
        name, suffix = base, 2
        while name in names:
            name, suffix = f"{base}-{suffix}", suffix + 1
        names.add(name)
        kept = 0
        ranges = find_utterances(samples, args.max_gap_ms)
        if args.noise:
            noise = pauses(samples, ranges)
            if len(noise) >= SAMPLE_RATE:
                args.noise.mkdir(parents=True, exist_ok=True)
                save(args.noise / f"pauses_{name}.wav", noise)
        for start, end in ranges:
            duration = (end - start) * 1000 // SAMPLE_RATE
            if not args.min_ms <= duration <= args.max_ms:
                print(f"{path.name}: discarded {duration} ms at {start / SAMPLE_RATE:.2f} s")
                continue
            sample = samples[max(0, start - pad):end + pad]
            sample = sample - sample.mean()
            sample *= db_to_gain(args.peak_db) / max(np.abs(sample).max(), 1e-6)
            kept += 1
            target = args.output / f"{name}__{kept}.wav"
            save(target, sample)
            print(f"{path.name} -> {target.name} ({len(sample) * 1000 // SAMPLE_RATE} ms)")
        if kept == 0:
            print(f"{path.name}: WARNING no wake word found", file=sys.stderr)
        created += kept
    print(f"{created} samples created in {args.output}")
    return 1 if failed or created == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
