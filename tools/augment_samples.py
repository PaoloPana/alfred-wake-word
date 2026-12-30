#!/usr/bin/env python3
"""Generates the train and test folders for `rustpotter-cli train` from the prepared samples.

Every variant gets a random pitch, speed, volume, echo, position and background noise. The variants
of a recording all go either in train or in test, so the test accuracy is not measured on
recordings seen during the training (with a single recording, this is done for each repetition).

    tools/augment_samples.py recordings/clean dataset --negatives recordings/negatives --noise recordings/noise
"""

import argparse
import math
import multiprocessing
import os
import sys
from pathlib import Path

import numpy as np

from wavlib import FRAME, SAMPLE_RATE, audio_files, db_to_gain, ffmpeg, load, rms, save

NOISE_COLORS = {"white": 0.0, "pink": 0.5, "brown": 1.0}


def change_pitch_and_speed(samples, semitones, speed):
    """Resamples to move the pitch, then corrects the duration with atempo."""
    ratio = 2 ** (semitones / 12)
    rate = round(SAMPLE_RATE * ratio)
    filters = f"asetrate={rate},aresample={SAMPLE_RATE},atempo={speed * SAMPLE_RATE / rate:.6f}"
    raw = ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", "1"]
    return ffmpeg([*raw, "-i", "pipe:0", "-af", filters, *raw, "pipe:1"], samples.astype("<f4").tobytes())


def add_echo(samples, rng):
    """Simulates a room with a decaying noise impulse response."""
    decay = rng.uniform(0.1, 0.4)
    time = np.arange(int(decay * SAMPLE_RATE)) / SAMPLE_RATE
    response = rng.normal(size=len(time)) * np.exp(-6.9 * time / decay)
    response *= rng.uniform(0.1, 0.5) / np.sqrt(np.sum(response ** 2))
    response[0] = 1.0
    size = len(samples) + len(response) - 1
    return np.fft.irfft(np.fft.rfft(samples, size) * np.fft.rfft(response, size), size)[:len(samples)]


def synthetic_noise(length, rng):
    kind = rng.choice([*NOISE_COLORS, "hum"])
    if kind == "hum":
        time = np.arange(length) / SAMPLE_RATE
        noise = sum(rng.uniform(0.2, 1) / n * np.sin(2 * np.pi * 50 * n * time + rng.uniform(0, 6.28))
                    for n in range(1, 8))
        return noise + rng.normal(size=length) * 0.05
    spectrum = np.fft.rfft(rng.normal(size=length))
    frequencies = np.maximum(np.fft.rfftfreq(length, 1 / SAMPLE_RATE), 20)
    return np.fft.irfft(spectrum / frequencies ** NOISE_COLORS[kind], length)


def cut(samples, length, rng):
    """Takes a random part of `samples`, repeating it if it is too short."""
    if len(samples) < length:
        samples = np.tile(samples, math.ceil(length / len(samples)))
    start = rng.integers(0, len(samples) - length + 1)
    return samples[start:start + length]


def background(length, noises, rng):
    """Returns noise with RMS 1: a real one, if available, in 7 cases out of 10."""
    noise = synthetic_noise(length, rng)
    if noises and rng.random() < 0.7:
        real = cut(noises[rng.integers(len(noises))], length, rng)
        if rms(real) > 1e-5:
            noise = real
    return noise / max(rms(noise), 1e-9)


def place(samples, window, rng):
    """Puts the sample at a random position of the window."""
    samples = samples[:window]
    result = np.zeros(window)
    start = rng.integers(0, window - len(samples) + 1)
    result[start:start + len(samples)] = samples
    return result


def finish(samples, level, noises, args, rng):
    """Adds the background noise and sets the volume; `level` is the RMS of the voice."""
    snr = rng.uniform(args.snr_min, args.snr_max)
    result = samples + background(len(samples), noises, rng) * level * db_to_gain(-snr)
    peak = max(np.abs(result).max(), 1e-9)
    return result / peak * db_to_gain(rng.uniform(args.volume_min, args.volume_max))


def vary(sample, window, noises, args, rng):
    speed = rng.uniform(1 - args.speed, 1 + args.speed)
    # a slowed down sample must still fit in the window
    speed = max(speed, len(sample) / (window * 0.98))
    voice = change_pitch_and_speed(sample, rng.uniform(-args.pitch, args.pitch), speed)
    level = rms(voice)
    placed = place(voice, window, rng)
    if rng.random() < 0.5:
        placed = add_echo(placed, rng)
    return finish(placed, level, noises, args, rng)


def split_recordings(paths, test_ratio, rng):
    """Splits by recording: `<recording>__<n>.wav` files with the same recording stay together."""
    groups = {}
    for path in paths:
        groups.setdefault(path.stem.rsplit("__", 1)[0], []).append(path)
    if len(groups) < 2:
        if len(paths) < 2:
            sys.exit("At least 2 samples are needed, one of them is used for the test")
        print("WARNING: a single recording, its repetitions are split between train and test", file=sys.stderr)
        groups = {path.stem: [path] for path in paths}
    names = sorted(groups)
    rng.shuffle(names)
    test_count = min(max(1, round(len(names) * test_ratio)), len(names) - 1)
    return {"test": [p for n in names[:test_count] for p in groups[n]],
            "train": [p for n in names[test_count:] for p in groups[n]]}


def split_audio(tracks, test_ratio):
    """Uses the end of every long recording for the test."""
    limits = [int(len(track) * (1 - test_ratio)) for track in tracks]
    return {"train": [t[:n] for t, n in zip(tracks, limits) if n],
            "test": [t[n:] for t, n in zip(tracks, limits) if n < len(t)]}


def windows(track, window, hop):
    if len(track) <= window:
        return [np.pad(track, (0, window - len(track)))]
    return [track[start:start + window] for start in range(0, len(track) - window + 1, hop)]


def write_positives(folder, name, sample, window, noise, args, rng):
    prefix = f"[{args.label}]{name}"
    save(folder / f"{prefix}_orig.wav", finish(place(sample, window, rng), rms(sample), noise, args, rng))
    for index in range(args.variants):
        save(folder / f"{prefix}_{index:03}.wav", vary(sample, window, noise, args, rng))
    return args.variants + 1, 0


def write_partials(folder, name, sample, window, noise, args, rng):
    """Half a wake word is not the wake word."""
    count = max(1, args.variants // 5)
    for index in range(count):
        size = int(len(sample) * rng.uniform(0.3, 0.45))
        piece = sample[:size] if index % 2 else sample[-size:]
        save(folder / f"partial_{name}_{index:03}.wav", vary(piece, window, noise, args, rng))
    return 0, count


def write_negatives(folder, name, track, window, noise, args, rng):
    chunks = windows(track, window, args.negative_hop_ms * SAMPLE_RATE // 1000)
    for index, chunk in enumerate(chunks):
        level = max(rms(chunk), 1e-4)
        save(folder / f"negative_{name}_{index:05}.wav", finish(chunk, level, noise, args, rng))
    return 0, len(chunks)


def write_noises(folder, count, window, noise, args, rng):
    for index in range(count):
        sound = background(window, noise, rng)
        sound *= db_to_gain(rng.uniform(-60, args.volume_max)) / np.abs(sound).max()
        save(folder / f"noise_{index:05}.wav", sound)
    return 0, count


def run_task(task):
    function, *arguments, seed = task
    return function(*arguments, np.random.default_rng(seed))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path, help="folder created by prepare_recordings.py")
    parser.add_argument("output", type=Path, help="dataset folder, train/ and test/ are created inside")
    parser.add_argument("--label", default="alfred", help="wake word label (default: %(default)s)")
    parser.add_argument("--variants", type=int, default=150, help="variants per sample (default: %(default)s)")
    parser.add_argument("--negatives", type=Path, help="recordings WITHOUT the wake word (speech, TV, room)")
    parser.add_argument("--noise", type=Path, help="background noises to mix with the samples")
    parser.add_argument("--pitch", type=float, default=2.5, help="max semitones up or down (default: %(default)s)")
    parser.add_argument("--speed", type=float, default=0.12, help="max speed change (default: %(default)s)")
    parser.add_argument("--snr-min", type=float, default=5, help="loudest noise, dB (default: %(default)s)")
    parser.add_argument("--snr-max", type=float, default=45, help="quietest noise, dB (default: %(default)s)")
    parser.add_argument("--negative-hop-ms", type=int, default=120,
                        help="distance between the windows taken from the negatives (default: %(default)s)")
    parser.add_argument("--volume-min", type=float, default=-24, help="lowest peak, dBFS (default: %(default)s)")
    parser.add_argument("--volume-max", type=float, default=-1, help="highest peak, dBFS (default: %(default)s)")
    parser.add_argument("--test-ratio", type=float, default=0.3, help="part used for the test (default: %(default)s)")
    parser.add_argument("--seed", type=int, default=0, help="same seed, same dataset (default: %(default)s)")
    args = parser.parse_args()

    rng = np.random.default_rng(args.seed)
    parts = split_recordings(audio_files(args.input), args.test_ratio, rng)
    samples = {part: [(path.stem, load(path)) for path in paths] for part, paths in parts.items()}
    longest = max(len(sample) for group in samples.values() for _, sample in group)
    # every file has the same duration, a multiple of the rustpotter frame, with 200 ms of margin
    window = math.ceil((longest * (1 + args.speed) + 0.2 * SAMPLE_RATE) / FRAME) * FRAME
    empty = {"train": [], "test": []}
    noises = split_audio([load(p) for p in audio_files(args.noise)], args.test_ratio) if args.noise else empty
    negatives = split_audio([load(p) for p in audio_files(args.negatives)], args.test_ratio) if args.negatives else empty

    for part in samples:
        folder = args.output / part
        folder.mkdir(parents=True, exist_ok=True)
        if any(folder.iterdir()):
            sys.exit(f"{folder} is not empty: remove it or choose another output folder")
    seeds = np.random.SeedSequence(args.seed)
    with multiprocessing.Pool(max(1, (os.cpu_count() or 2) - 1)) as pool:
        for part, group in samples.items():
            folder, noise = args.output / part, noises[part]
            tasks = []
            for name, sample in group:
                tasks += [(function, folder, name, sample, window, noise, args)
                          for function in (write_positives, write_partials)]
            tasks += [(write_negatives, folder, f"{number:03}", track, window, noise, args)
                      for number, track in enumerate(negatives[part])]
            # only noise, as many as the positive samples
            tasks.append((write_noises, folder, len(group) * (args.variants + 1), window, noise, args))
            # every task has its own seed, so the result does not depend on the execution order
            counts = pool.map(run_task, [(*task, seed) for task, seed in zip(tasks, seeds.spawn(len(tasks)))],
                              chunksize=1)
            positive, negative = (sum(column) for column in zip(*counts))
            print(f"{part}: {positive} wake words from {len(group)} samples, {negative} negatives")
    print(f"Duration of every file: {window * 1000 // SAMPLE_RATE} ms")
    if not args.negatives:
        print("WARNING: no real speech among the negatives, the model may react to any voice (see --negatives)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
