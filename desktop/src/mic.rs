use std::sync::mpsc;
use std::time::Duration;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

pub const MAX_SECONDS: u64 = 60;

const MIN_SECONDS: f32 = 0.3;

pub struct Take {
    pub rate: u32,
    pub samples: Vec<f32>,
}

impl Take {
    pub fn seconds(&self) -> f32 {
        self.samples.len() as f32 / self.rate.max(1) as f32
    }

    pub fn muted(&self) -> bool {
        self.samples.iter().all(|s| *s == 0.0)
    }

    pub fn too_short(&self) -> bool {
        self.seconds() < MIN_SECONDS
    }

    pub fn wav(&self) -> Vec<u8> {
        let data = u32::try_from(self.samples.len() * 2).unwrap_or(u32::MAX);
        let mut out = Vec::with_capacity(44 + self.samples.len() * 2);
        out.extend_from_slice(b"RIFF");
        out.extend_from_slice(&(36 + data).to_le_bytes());
        out.extend_from_slice(b"WAVEfmt ");
        out.extend_from_slice(&16u32.to_le_bytes());
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&self.rate.to_le_bytes());
        out.extend_from_slice(&(self.rate * 2).to_le_bytes());
        out.extend_from_slice(&2u16.to_le_bytes());
        out.extend_from_slice(&16u16.to_le_bytes());
        out.extend_from_slice(b"data");
        out.extend_from_slice(&data.to_le_bytes());
        for s in &self.samples {
            out.extend_from_slice(&((s.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes());
        }
        out
    }

    pub fn wav_16khz(&self) -> Vec<u8> {
        let target_rate = 16_000u32;
        if self.rate <= target_rate || self.samples.is_empty() {
            return self.wav();
        }
        let ratio = self.rate as f64 / f64::from(target_rate);
        let out_len = ((self.samples.len() as f64) / ratio).floor() as usize;
        let mut downsampled = Vec::with_capacity(out_len.max(1));
        for i in 0..out_len.max(1) {
            let pos = (i as f64) * ratio;
            let idx = (pos as usize).min(self.samples.len() - 1);
            let next = (idx + 1).min(self.samples.len() - 1);
            let frac = (pos - idx as f64) as f32;
            downsampled.push(self.samples[idx] * (1.0 - frac) + self.samples[next] * frac);
        }
        Take {
            rate: target_rate,
            samples: downsampled,
        }
        .wav()
    }
}

pub fn level(chunk: &[f32]) -> f32 {
    if chunk.is_empty() {
        return 0.0;
    }
    let rms = (chunk.iter().map(|s| s * s).sum::<f32>() / chunk.len() as f32).sqrt();
    (rms * 8.0).sqrt().min(1.0)
}

fn mono(data: &[f32], channels: usize) -> impl Iterator<Item = f32> + '_ {
    data.chunks_exact(channels.max(1))
        .map(move |f| f.iter().sum::<f32>() / f.len() as f32)
}

pub fn devices() -> Vec<String> {
    let host = cpal::default_host();
    host.input_devices()
        .map(|all| all.map(|d| d.to_string()).collect())
        .unwrap_or_default()
}

fn pick(name: Option<&str>) -> Result<cpal::Device, String> {
    let host = cpal::default_host();
    let named = name.and_then(|n| host.input_devices().ok()?.find(|d| d.to_string() == n));
    named
        .or_else(|| host.default_input_device())
        .ok_or_else(|| "Микрофон не найден: подключи его или выбери другой правым кликом по значку.".into())
}

type Shared = std::sync::Arc<std::sync::Mutex<Vec<f32>>>;

pub struct Recorder {
    stop: mpsc::Sender<()>,
    done: mpsc::Receiver<Take>,
}

impl Recorder {
    pub fn start(
        device: Option<&str>,
        level: impl Fn(f32) + Send + 'static,
        ended: impl FnOnce() + Send + 'static,
    ) -> Result<Self, String> {
        let device = pick(device)?;
        let (stop, stopped) = mpsc::channel::<()>();
        let (done_tx, done) = mpsc::channel();
        let (ready_tx, ready) = mpsc::channel();
        std::thread::spawn(move || {
            let run = || -> Result<(cpal::Stream, Shared, u32), String> {
                let config = device
                    .default_input_config()
                    .map_err(|e| format!("Микрофон не отдаёт звук: {e}"))?;
                let rate = config.sample_rate();
                let channels = usize::from(config.channels());
                let got: Shared = Default::default();
                let into = got.clone();
                let every = (rate / 20).max(1) as usize;
                let mut tail = Vec::with_capacity(every);
                let mut feed = move |data: &[f32]| {
                    let mut all = into.lock().expect("замок записи не отравлен");
                    for sample in mono(data, channels) {
                        all.push(sample);
                        tail.push(sample);
                        if tail.len() >= every {
                            level(self::level(&tail));
                            tail.clear();
                        }
                    }
                };
                let stream_config: cpal::StreamConfig = config.into();
                let fail = |e: cpal::Error| eprintln!("микрофон: {e}");
                let stream = match config.sample_format() {
                    cpal::SampleFormat::F32 => {
                        device.build_input_stream(stream_config, move |d: &[f32], _: &_| feed(d), fail, None)
                    }
                    cpal::SampleFormat::I16 => device.build_input_stream(
                        stream_config,
                        move |d: &[i16], _: &_| feed(&d.iter().map(|s| f32::from(*s) / 32768.0).collect::<Vec<_>>()),
                        fail,
                        None,
                    ),
                    cpal::SampleFormat::I32 => device.build_input_stream(
                        stream_config,
                        move |d: &[i32], _: &_| {
                            feed(&d.iter().map(|s| *s as f32 / 2_147_483_648.0).collect::<Vec<_>>())
                        },
                        fail,
                        None,
                    ),
                    other => return Err(format!("Микрофон пишет в формате {other}, такой не читаю.")),
                }
                .map_err(|e| format!("Микрофон не включился: {e}"))?;
                stream.play().map_err(|e| format!("Микрофон не включился: {e}"))?;
                Ok((stream, got, rate))
            };
            match run() {
                Err(e) => {
                    let _ = ready_tx.send(Err(e));
                }
                Ok((stream, got, rate)) => {
                    let _ = ready_tx.send(Ok(()));
                    let timed_out = matches!(
                        stopped.recv_timeout(Duration::from_secs(MAX_SECONDS)),
                        Err(mpsc::RecvTimeoutError::Timeout)
                    );
                    drop(stream);
                    if timed_out {
                        ended();
                        return;
                    }
                    let samples = std::mem::take(&mut *got.lock().expect("замок записи не отравлен"));
                    let _ = done_tx.send(Take { rate, samples });
                }
            }
        });
        ready.recv().map_err(|_| "Микрофон не включился.".to_string())??;
        Ok(Self { stop, done })
    }

    pub fn cancel(self) {
        let _ = self.stop.send(());
    }

    pub fn finish(self) -> Option<Take> {
        let _ = self.stop.send(());
        self.done.recv().ok()
    }
}

pub struct Slot<T> {
    next: u64,
    held: Option<(u64, T)>,
}

impl<T> Default for Slot<T> {
    fn default() -> Self {
        Self { next: 0, held: None }
    }
}

impl<T> Slot<T> {
    pub fn busy(&self) -> bool {
        self.held.is_some()
    }

    pub fn mark(&mut self) -> u64 {
        self.next += 1;
        self.next
    }

    pub fn put(&mut self, mark: u64, item: T) {
        self.held = Some((mark, item));
    }

    pub fn put_if_current(&mut self, mark: u64, item: T) -> Result<(), T> {
        if self.next != mark || self.busy() {
            return Err(item);
        }
        self.put(mark, item);
        Ok(())
    }

    pub fn invalidate(&mut self) {
        self.mark();
    }

    pub fn end_own(&mut self, mark: u64) -> Option<T> {
        if self.next == mark {
            self.invalidate();
        }
        self.take_own(mark)
    }

    pub fn take_marked(&mut self) -> Option<(u64, T)> {
        self.held.take()
    }

    pub fn take(&mut self) -> Option<T> {
        self.take_marked().map(|(_, item)| item)
    }

    pub fn take_own(&mut self, mark: u64) -> Option<T> {
        match &self.held {
            Some((m, _)) if *m == mark => self.take(),
            _ => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_take_that_stopped_itself_clears_only_its_own_place() {
        let mut slot = Slot::default();
        let first = slot.mark();
        slot.put(first, "первая");
        assert_eq!(slot.take(), Some("первая"));
        let second = slot.mark();
        slot.put(second, "вторая");
        assert_eq!(slot.take_own(first), None, "вставшая сама первая не трогает вторую");
        assert!(slot.busy());
        assert_eq!(slot.take_own(second), Some("вторая"));
        assert!(!slot.busy());
    }

    #[test]
    fn hiding_during_start_invalidates_only_the_reserved_recording() {
        let mut slot = Slot::default();
        let pending = slot.mark();
        slot.invalidate();
        assert_eq!(slot.put_if_current(pending, "old"), Err("old"));
        let active = slot.mark();
        assert_eq!(slot.put_if_current(active, "new"), Ok(()));
        assert_eq!(slot.take_own(pending), None);
        assert_eq!(slot.take_own(active), Some("new"));
    }

    #[test]
    fn a_take_becomes_a_mono_wav_at_its_own_rate() {
        let take = Take {
            rate: 48_000,
            samples: vec![0.0, 0.5, -1.0, 2.0],
        };
        let wav = take.wav();
        assert_eq!(&wav[..4], b"RIFF");
        assert_eq!(u32::from_le_bytes(wav[24..28].try_into().unwrap()), 48_000);
        assert_eq!(u16::from_le_bytes(wav[22..24].try_into().unwrap()), 1, "моно");
        let pcm: Vec<i16> = wav[44..].chunks(2).map(|c| i16::from_le_bytes([c[0], c[1]])).collect();
        assert_eq!(pcm, [0, 16383, -32767, 32767]);
        assert_eq!(u32::from_le_bytes(wav[40..44].try_into().unwrap()), 8);
    }

    #[test]
    fn wav_16khz_downsamples_48khz_to_16khz() {
        let take = Take {
            rate: 48_000,
            samples: vec![0.25; 48_000],
        };
        let wav = take.wav_16khz();
        assert_eq!(u32::from_le_bytes(wav[24..28].try_into().unwrap()), 16_000);
        assert_eq!(u32::from_le_bytes(wav[40..44].try_into().unwrap()), 32_000);
    }

    #[test]
    fn channels_are_averaged_into_one() {
        let out: Vec<f32> = mono(&[1.0, 0.0, 0.5, 0.5, -1.0, 1.0], 2).collect();
        assert_eq!(out, [0.5, 0.5, 0.0]);
    }

    #[test]
    fn silence_without_permission_and_a_tap_are_told_apart_from_speech() {
        let zeros = Take {
            rate: 16_000,
            samples: vec![0.0; 16_000],
        };
        assert!(zeros.muted() && !zeros.too_short());
        let tap = Take {
            rate: 16_000,
            samples: vec![0.1; 1_000],
        };
        assert!(tap.too_short() && !tap.muted());
    }

    #[test]
    fn level_grows_with_loudness_and_stays_within_one() {
        assert_eq!(level(&[]), 0.0);
        assert_eq!(level(&[0.0; 100]), 0.0);
        assert!(level(&[0.01; 100]) < level(&[0.1; 100]));
        assert_eq!(level(&[1.0; 100]), 1.0);
    }

    #[test]
    fn max_duration_stays_well_under_server_wav_and_chunk_limits() {
        let max_samples = (MAX_SECONDS as usize) * 16_000;
        let wav_bytes = 44 + max_samples * 2;
        assert!(wav_bytes <= 4 * 1024 * 1024, "wav_bytes={wav_bytes} exceeds MAX_WAV_BYTES");
        let b64_len = wav_bytes.div_ceil(3) * 4;
        let chunks = b64_len.div_ceil(20_480);
        assert!(chunks < 256, "chunks={chunks} must be strictly below MAX_CHUNK_COUNT=256");
    }
}
