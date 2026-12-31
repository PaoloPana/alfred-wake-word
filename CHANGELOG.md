# Changelog

## [Unreleased] - yyyy-mm-dd

## [0.4.0] - 2026-12-31
### Added
- "Ehi Alfred" wake word model (`models/alfred.rpn`)
- `tools/prepare_recordings.py` and `tools/augment_samples.py`, to train the model from voice recordings (see `models/README.md`)

### Changed
- Updated alfred-core to 0.5.0: the transport is now an MQTT 5 broker. In `config.toml` replace `url`, `pub_port` and `sub_port` with `broker_url = "mqtt://127.0.0.1:1883"`; all modules must be on the same alfred-core transport
- Replaced Porcupine (`pv_porcupine`: Picovoice retired its Rust SDK and yanked every version from crates.io) with the open source [rustpotter](https://github.com/GiviMAD/rustpotter) wake word engine: no access key needed, the model is built from your own recordings (see `models/README.md`)
- Replaced `pv_recorder` (Picovoice retired its Rust SDK and yanked every version from crates.io) with a `cpal`-based recorder
- `device_name` now matches the ALSA device id (e.g. `hw:CARD=Device,DEV=0`) or its description; empty or `default` selects the default input device

### Fixed
- The section of `config.toml` is `[wake_word]`, the one the module actually reads (it was `[wake-word]`)
- The module answers to `module.info.request` while it is listening to the microphone

### Removed
- `porcupine_access_key`, `ppn_model`, `lang_model`, `library_path`, `porcupine_library_path` and `recorder_library_path` options (use `wakeword_model` and optionally `threshold`, `avg_threshold`, `min_scores`, `gain_normalizer`, `band_pass`)
- Porcupine models and the `libpv_porcupine` / `libpv_recorder` libraries from the release archive

## [0.3.0] - 2025-01-11
### Added
- Added models folder to release archive
- Added pv_porcupine and pv_recorder libraries to release archive

## [0.2.0] - 2025-01-11

## [0.1.0] - 2025-01-04

### Added
- Added CI/CD 
