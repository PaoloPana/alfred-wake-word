# Wake word models

The wake word is detected with [rustpotter](https://github.com/GiviMAD/rustpotter).
Put the model here and set its path as `wakeword_model` in `config.toml`.

`alfred.rpn` detects "ehi Alfred". It is a `medium` network trained with the procedure below and it
is meant to be used with `threshold = "0.8"` and `min_scores = "8"`.

## Training the "ehi Alfred" model

Requirements: `ffmpeg`, `python3-numpy` and the CLI (`--locked` is required, newer dependency
versions do not build):

```sh
cargo install rustpotter-cli --locked
```

1. Put the recordings (any format, e.g. Telegram voice messages) in these folders, ignored by git:
   - `recordings/raw`: "ehi Alfred", even repeated in the same file with a pause of about 1 second.
     Use different voices, tones, distances and, if possible, the microphone used by the module
   - `recordings/negatives`: at least 10-20 minutes of speech **without** the wake word
   - `recordings/noise`: optional background noises
2. Convert the recordings to trimmed 16 kHz mono WAV files; the pauses are saved as noise:

   ```sh
   tools/prepare_recordings.py recordings/raw recordings/clean --noise recordings/noise
   ```

3. Generate the variants (pitch, speed, volume, echo, noise) and the negative samples in
   `dataset/train` and `dataset/test` (remove an existing `dataset` first):

   ```sh
   tools/augment_samples.py recordings/clean dataset --negatives recordings/negatives --noise recordings/noise
   ```

4. Train the model and check it in real time:

   ```sh
   rustpotter-cli train -t medium --train-dir dataset/train --test-dir dataset/test --test-epochs 50 -e 300 -l 0.06 models/alfred.rpn
   rustpotter-cli devices
   rustpotter-cli spot -g -t 0.8 -m 8 -i <index> models/alfred.rpn
   ```

The accuracy printed by the training is not enough to judge a model: run `rustpotter-cli test` on
long recordings with and without the wake word too.

## Tuning

If the wake word is missed lower `threshold` or `min_scores` in `config.toml`, if there are false
detections raise them. More real recordings improve the model more than more variants.

## Without training

`rustpotter-cli build --name alfred --path models/alfred.rpw recordings/clean/*.wav` builds a
reference: a few samples are enough and no negatives are needed, but it is less reliable with
background noise. Use it with a lower threshold (about 0.45).
