//! Runs batch transcription in a child process so a native ASR crash cannot
//! take down the desktop app or poison its in-process model manager.

use anyhow::{anyhow, Context, Result};
use serde::Deserialize;
use std::io::Read;
use std::process::{Child, Command, Output, Stdio};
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
    let output = wait_for_child(&mut child)?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(anyhow!(
            "Transcription worker exited with {}: {}",
            output.status,
            stderr.trim()
        ));
    }
    let result: WorkerOutput = serde_json::from_slice(&output.stdout)
        .context("Parse transcription worker JSON output")?;
    Ok(result.text)
}

fn wait_for_child(child: &mut Child) -> Result<Output> {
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
        match child.try_wait() {
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = stdout_reader.join();
                let _ = stderr_reader.join();
                return Err(error).context("Check transcription worker status");
            }
            Ok(Some(status)) => {
                let stdout = stdout_reader
                    .join()
                    .map_err(|_| anyhow!("Transcription worker stdout reader panicked"))??;
                let stderr = stderr_reader
                    .join()
                    .map_err(|_| anyhow!("Transcription worker stderr reader panicked"))??;
                return Ok(Output {
                    status,
                    stdout,
                    stderr,
                });
            }
            Ok(None) if started.elapsed() >= WORKER_TIMEOUT => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = stdout_reader.join();
                let _ = stderr_reader.join();
                return Err(anyhow!("Transcription worker timed out after {WORKER_TIMEOUT:?}"));
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(50)),
        }
    }
}

#[cfg(all(test, target_os = "windows"))]
mod tests {
    use super::wait_for_child;
    use std::process::{Command, Stdio};

    #[test]
    fn a_failed_worker_does_not_block_the_next_worker() {
        let mut failed = Command::new("cmd.exe")
            .args(["/C", "exit", "/B", "23"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start failing child");
        let failed = wait_for_child(&mut failed).expect("collect failing child");
        assert!(!failed.status.success());

        let mut next = Command::new("cmd.exe")
            .args(["/C", "echo recovery-worker-started"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start next child");
        let next = wait_for_child(&mut next).expect("collect next child");
        assert!(next.status.success());
        assert!(String::from_utf8_lossy(&next.stdout).contains("recovery-worker-started"));
    }
}
