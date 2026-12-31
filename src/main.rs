mod recorder;

use std::error::Error;
use std::str::FromStr;
use std::thread;
use alfred_core::AlfredModule;
use alfred_core::config::Config;
use alfred_core::log::{debug, info};
use alfred_core::message::{Message, MessageType};
use alfred_core::tokio;
use alfred_core::tokio::sync::mpsc::{unbounded_channel, UnboundedSender};
use rustpotter::{Rustpotter, RustpotterConfig, SampleFormat};
use crate::recorder::{Recorder, SAMPLE_RATE};

const MODULE_NAME: &str = "wake_word";
const TRIGGERED_EVENT: &str = "triggered";

/// Name of the detected wake word, or the reason why the detection stopped.
type Detection = Result<String, String>;

fn get_value<T: FromStr>(config: &Config, key: &str) -> Result<Option<T>, Box<dyn Error>> {
    Ok(config.get_module_value(key)
        .map(|value| value.parse::<T>()
            .map_err(|_| format!("Invalid value for {key}: \"{value}\" (values must be quoted, e.g. {key} = \"...\")")))
        .transpose()?)
}

fn get_rustpotter_config(config: &Config) -> Result<RustpotterConfig, Box<dyn Error>> {
    let mut rustpotter_config = RustpotterConfig::default();
    rustpotter_config.fmt.sample_rate = usize::try_from(SAMPLE_RATE)?;
    rustpotter_config.fmt.sample_format = SampleFormat::I16;
    rustpotter_config.fmt.channels = 1;
    let detector = &mut rustpotter_config.detector;
    detector.threshold = get_value(config, "threshold")?.unwrap_or(detector.threshold);
    detector.avg_threshold = get_value(config, "avg_threshold")?.unwrap_or(detector.avg_threshold);
    detector.min_scores = get_value(config, "min_scores")?.unwrap_or(detector.min_scores);
    rustpotter_config.filters.gain_normalizer.enabled = get_value(config, "gain_normalizer")?.unwrap_or(true);
    rustpotter_config.filters.band_pass.enabled = get_value(config, "band_pass")?.unwrap_or(false);
    Ok(rustpotter_config)
}

fn get_rustpotter(config: &Config) -> Result<Rustpotter, Box<dyn Error>> {
    let model = config.get_module_value("wakeword_model")
        .ok_or_else(|| format!("wakeword_model not found in the [{MODULE_NAME}] section of config.toml"))?;
    let mut rustpotter = Rustpotter::new(&get_rustpotter_config(config)?)?;
    rustpotter.add_wakeword_from_file(MODULE_NAME, &model)
        .map_err(|err| format!("Unable to load the wake word model {model}: {err} (see models/README.md)"))?;
    Ok(rustpotter)
}

/// Reads the microphone until an error occurs or the receiver of `detections` is dropped.
fn detect(mut rustpotter: Rustpotter, device_name: Option<&str>, detections: &UnboundedSender<Detection>) -> Result<(), Box<dyn Error>> {
    debug!("Devices available: {:?}", Recorder::available_devices()?);
    let recorder = Recorder::new(device_name, rustpotter.get_samples_per_frame())?;
    recorder.start()?;
    info!("Listening for wake words...");
    loop {
        if let Some(detection) = rustpotter.process_samples(recorder.read()?) {
            info!("Detected {} (score: {}, avg score: {})", detection.name, detection.score, detection.avg_score);
            if detections.send(Ok(detection.name)).is_err() {
                return Ok(());
            }
        }
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn Error>> {
    env_logger::init();
    let mut module = AlfredModule::new(MODULE_NAME, env!("CARGO_PKG_VERSION")).await?;
    let device_name = module.config.get_module_value("device_name");
    // checked before starting the thread, so a wrong configuration stops the module immediately
    get_rustpotter(&module.config)?;
    let config = Config::read(Some(MODULE_NAME));

    // the capture blocks, so it runs in its own thread: the module keeps answering to the other ones
    let (sender, mut detections) = unbounded_channel();
    thread::spawn(move || {
        let result = get_rustpotter(&config).and_then(|rustpotter| detect(rustpotter, device_name.as_deref(), &sender));
        if let Err(err) = result {
            // the receiver is gone if the module is stopping: nothing to report
            let _ = sender.send(Err(err.to_string()));
        }
    });

    loop {
        tokio::select! {
            detection = detections.recv() => {
                detection.ok_or("The detection thread stopped")??;
                let message = Message { message_type: MessageType::Audio, ..Message::default() };
                module.send_event(MODULE_NAME, TRIGGERED_EVENT, &message).await?;
            },
            // answers to the module info requests; no other topic is listened to
            received = module.receive() => { received?; }
        }
    }
}
