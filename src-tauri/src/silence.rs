// Adapted from klava-nevinovata v0.10.3-4, Egor Sokolov, GPL-3.0-or-later.
/// RMS a whole buffer needs to reach the decoder (−46 dBFS). Whisper makes up
/// plausible phrases on audio with no speech in it, so near-silence is cut.
const RMS_SILENCE_THRESHOLD: f64 = 0.005;
/// A 30 ms frame at 16 kHz.
const GATE_FRAME: usize = 480;
/// A quiet recording still passes when `GATE_ACTIVE_FRAMES` of any
/// `GATE_WINDOW_FRAMES` consecutive full frames reach the RMS threshold: a
/// soft voice between long pauses (or behind a hardware noise gate) has speech
/// level inside its phrases, but the pauses pull the whole-buffer RMS down.
/// Frames are judged by energy, not by how long a sound lasts: ten loud frames
/// within 420 ms take roughly 300 ms of sound at speech level, give or take a
/// frame of phase, while a breath, a knock or a run of keystrokes in a quiet
/// room is usually shorter or sparser.
const GATE_WINDOW_FRAMES: u32 = 14;
const GATE_ACTIVE_FRAMES: u32 = 10;

/// Shared by ordinary batch decoding, a background file before its model
/// loads, and each background chunk. One pass, no allocation; stops at the
/// first window with enough active frames.
pub(crate) fn is_near_silent(audio: &[f32]) -> bool {
    if audio.is_empty() {
        return true;
    }
    let window = (1u16 << GATE_WINDOW_FRAMES) - 1;
    let mut total = 0.0f64;
    let mut active = 0u16; // the last GATE_WINDOW_FRAMES full frames, newest in bit 0
    for frame in audio.chunks(GATE_FRAME) {
        let energy: f64 = frame.iter().map(|&s| f64::from(s) * f64::from(s)).sum();
        total += energy;
        // A shorter tail counts towards the whole-buffer RMS only.
        if frame.len() == GATE_FRAME {
            active =
                ((active << 1) | u16::from(reaches_rms_threshold(energy, GATE_FRAME))) & window;
            if active.count_ones() >= GATE_ACTIVE_FRAMES {
                return false;
            }
        }
    }
    !reaches_rms_threshold(total, audio.len())
}

fn reaches_rms_threshold(energy: f64, samples: usize) -> bool {
    energy >= RMS_SILENCE_THRESHOLD * RMS_SILENCE_THRESHOLD * samples as f64
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn quiet_phrase_survives_long_pauses() {
        let mut samples = vec![0.0; 160000];
        assert!(is_near_silent(&samples));
        samples[20000..20200].fill(0.02);
        assert!(is_near_silent(&samples));
        samples[20000..26000].fill(0.007);
        assert!(!is_near_silent(&samples));
        assert!(!is_near_silent(&[0.02; 3200]));
    }
}
