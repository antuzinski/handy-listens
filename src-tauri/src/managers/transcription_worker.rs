//! Runs batch transcription in a child process so a native ASR crash cannot
//! take down the desktop app or poison its in-process model manager.

use anyhow::{anyhow, Context, Result};
use serde::Deserialize;
use std::io::Read;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const WORKER_TIMEOUT: Duration = Duration::from_secs(20 * 60);

#[derive(Deserialize)]
struct WorkerOutput {
    text: String,
}

pub fn transcribe(samples: &[f32], model_id: &str) -> Result<String> {
    if samples.is_empty() {
        return Err(anyhow!("Recording has no audio samples"));
    }

    let temp_dir = tempfile::tempdir().context("Create temporary transcription directory")?;
    let wav_path = temp_dir.path().join("input.wav");
    crate::audio_toolkit::save_wav_file(&wav_path, samples)
        .context("Write temporary WAV for transcription worker")?;

    let executable = std::env::current_exe().context("Locate Handy executable")?;
    let mut child = Command::new(&executable)
        .arg("--transcribe-file")
        .arg(&wav_path)
        .arg("--model")
        .arg(model_id)
        .arg("--json")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .with_context(|| format!("Start transcription worker {}", executable.display()))?;
    let stdout = child.stdout.take().context("Capture transcription worker stdout")?;
    let stderr = child.stderr.take().context("Capture transcription worker stderr")?;
    let stdout_reader = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let result = stdout.take(16 * 1024 * 1024).read_to_end(&mut bytes);
        result.map(|_| bytes)
    });
    let stderr_reader = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let result = stderr.take(16 * 1024 * 1024).read_to_end(&mut bytes);
        result.map(|_| bytes)
    });

    let started = Instant::now();
    loop {
        match child.try_wait().context("Check transcription worker status")? {
            Some(status) => {
                let stdout = stdout_reader
                    .join()
                    .map_err(|_| anyhow!("Transcription worker stdout reader panicked"))??;
                let stderr = stderr_reader
                    .join()
                    .map_err(|_| anyhow!("Transcription worker stderr reader panicked"))??;
                if !status.success() {
                    let stderr = String::from_utf8_lossy(&stderr);
                    return Err(anyhow!(
                        "Transcription worker exited with {status}: {}",
                        stderr.trim()
                    ));
                }
                let result: WorkerOutput = serde_json::from_slice(&stdout)
                    .context("Parse transcription worker JSON output")?;
                return Ok(result.text);
            }
            None if started.elapsed() >= WORKER_TIMEOUT => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = stdout_reader.join();
                let _ = stderr_reader.join();
                return Err(anyhow!("Transcription worker timed out after {WORKER_TIMEOUT:?}"));
            }
            None => std::thread::sleep(Duration::from_millis(50)),
        }
    }
}
