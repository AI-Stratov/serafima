//! Local microphone recording lifecycle and chunked STT transcription IPC.

use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use base64::Engine as _;
use serde_json::{Value, json};
use tauri::{AppHandle, Emitter, Manager, State};
use tokio::sync::mpsc;

use super::surface::{self, VoicePhase};
use super::window::POPOVER_LABEL;
use super::{TrayRuntime, debug_log};
use crate::ui::UiError;
use crate::ui::controller::Controller;

const MIC_LEVEL_TIMEOUT: Duration = Duration::from_millis(200);

async fn forward_levels(mut received: mpsc::Receiver<f32>, mut publish: impl FnMut(f32)) {
    let mut audible = false;
    loop {
        let next = if audible {
            tokio::time::timeout(MIC_LEVEL_TIMEOUT, received.recv())
                .await
                .unwrap_or(Some(0.0))
        } else {
            received.recv().await
        };
        let Some(level) = next else {
            if audible {
                publish(0.0);
            }
            return;
        };
        audible = level > 0.0;
        publish(level);
    }
}

fn sanitize_mic_error(runtime: Option<&TrayRuntime>, raw: String) -> UiError {
    debug_log(&format!("mic error: {raw}"));
    if let Some(rt) = runtime {
        rt.record_diagnostic("mic", "mic_unavailable", &raw);
    }
    if raw.starts_with("Микрофон не отдаёт звук") {
        return UiError::new(
            "mic_unavailable",
            "Микрофон не отдаёт звук - проверь доступ к микрофону в настройках системы",
        );
    }
    if raw.starts_with("Микрофон не включился") {
        return UiError::new(
            "mic_unavailable",
            "Не удалось включить микрофон - проверь выбранное устройство ввода",
        );
    }
    UiError::new(
        "mic_unavailable",
        "Не удалось запустить запись с микрофона - проверь доступ и выбранное устройство",
    )
}

struct MicStartGuard<'a>(&'a AtomicBool);

impl Drop for MicStartGuard<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[tauri::command]
pub fn ui_tray_mic_devices() -> Vec<String> {
    crate::mic::devices()
}

#[tauri::command]
pub async fn ui_tray_mic_start(app: AppHandle, runtime: State<'_, TrayRuntime>) -> Result<Option<u64>, UiError> {
    if runtime
        .mic_starting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err(UiError::new("mic_busy", "Микрофон уже запускается"));
    }
    let _guard = MicStartGuard(&runtime.mic_starting);
    let mark = {
        let mut slot = runtime.recorder.lock().unwrap();
        if !runtime.surfaces.lock().unwrap().popover_visible() {
            return Ok(None);
        }
        if slot.busy() {
            return Err(UiError::new("mic_busy", "Запись уже идёт"));
        }
        slot.mark()
    };
    let device = runtime.prefs.lock().unwrap().mic_device.clone();
    let ended_app = app.clone();
    let (levels, received) = mpsc::channel(1);
    let recorder = tokio::task::spawn_blocking(move || {
        crate::mic::Recorder::start(
            device.as_deref(),
            move |level| {
                let _ = levels.try_send(level);
            },
            move || {
                let rt = ended_app.state::<TrayRuntime>();
                let mut slot = rt.recorder.lock().unwrap();
                if slot.end_own(mark).is_some() {
                    rt.set_mic_pinned(false);
                    surface::set_voice(&ended_app, &rt, mark, VoicePhase::Idle);
                    let _ = ended_app.emit_to(POPOVER_LABEL, "tray://mic-ended", mark);
                }
            },
        )
    })
    .await
    .map_err(|e| {
        debug_log(&format!("mic start join: {e}"));
        UiError::new("mic_unavailable", "Не удалось запустить запись с микрофона")
    })?
    .map_err(|e| sanitize_mic_error(Some(&runtime), e))?;
    let mut slot = runtime.recorder.lock().unwrap();
    if let Err(recorder) = slot.put_if_current(mark, recorder) {
        drop(slot);
        recorder.cancel();
        return Ok(None);
    }
    runtime.set_mic_pinned(true);
    surface::set_voice(&app, &runtime, mark, VoicePhase::Recording);
    tokio::spawn(forward_levels(received, move |level| {
        let runtime = app.state::<TrayRuntime>();
        surface::set_level(&app, &runtime, mark, level);
    }));
    Ok(Some(mark))
}

fn take_recording(
    app: &AppHandle,
    runtime: &TrayRuntime,
    session: Option<u64>,
    next: VoicePhase,
) -> Option<(u64, crate::mic::Recorder)> {
    let mut slot = runtime.recorder.lock().unwrap();
    let (mark, recorder) = match session {
        Some(mark) => (mark, slot.take_own(mark)?),
        None => {
            slot.invalidate();
            slot.take_marked()?
        }
    };
    runtime.set_mic_pinned(false);
    surface::set_voice(app, runtime, mark, next);
    Some((mark, recorder))
}

pub(super) fn cancel_recording(app: &AppHandle, runtime: &TrayRuntime, session: Option<u64>) {
    if let Some((mark, rec)) = take_recording(app, runtime, session, VoicePhase::Idle) {
        rec.cancel();
        let _ = app.emit_to(POPOVER_LABEL, "tray://mic-ended", mark);
    }
}

#[tauri::command]
pub fn ui_tray_mic_cancel(app: AppHandle, runtime: State<'_, TrayRuntime>, session: Option<u64>) {
    cancel_recording(&app, &runtime, session);
}

struct Transcription<'a> {
    app: &'a AppHandle,
    runtime: &'a TrayRuntime,
    mark: u64,
}

impl Drop for Transcription<'_> {
    fn drop(&mut self) {
        surface::set_voice(self.app, self.runtime, self.mark, VoicePhase::Idle);
    }
}

#[tauri::command]
pub async fn ui_tray_mic_stop_and_transcribe(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    language: Option<String>,
    session: Option<u64>,
) -> Result<Value, UiError> {
    let Some((mark, rec)) = take_recording(&app, &runtime, session, VoicePhase::Transcribing) else {
        return Err(UiError::new("mic_not_recording", "Запись не была запущена"));
    };
    let _transcription = Transcription {
        app: &app,
        runtime: &runtime,
        mark,
    };
    let take = tokio::task::spawn_blocking(move || rec.finish())
        .await
        .map_err(|e| {
            debug_log(&format!("mic join: {e}"));
            UiError::new("mic_unavailable", "Запись прервалась при остановке микрофона")
        })?
        .ok_or_else(|| UiError::new("mic_timeout", "Превышена максимальная длина записи (1 мин)"))?;
    if take.too_short() {
        return Err(UiError::new(
            "mic_too_short",
            "Запись слишком короткая - удерживай кнопку чуть дольше",
        ));
    }
    if take.muted() {
        return Err(UiError::new(
            "mic_muted",
            "Микрофон передаёт тишину - проверь доступ к микрофону",
        ));
    }
    let wav = take.wav_16khz();
    let encoded = base64::engine::general_purpose::STANDARD.encode(&wav);
    let clean_lang = language.map(|s| s.trim().to_string()).filter(|s| !s.is_empty());

    if encoded.len() <= 24_576 {
        let mut payload = json!({ "audio_b64": encoded });
        if let Some(lang) = clean_lang {
            payload["language"] = json!(lang);
        }
        return controller.direct_command("voice_bridge", "transcribe", payload).await;
    }

    let upload_id = crate::ui::journal::new_request_id();
    let chunk_size = 20_480usize;
    let total = encoded.len().div_ceil(chunk_size);
    for (idx, chunk) in encoded.as_bytes().chunks(chunk_size).enumerate() {
        let chunk_str = std::str::from_utf8(chunk).map_err(|e| {
            debug_log(&format!("base64 chunk utf8: {e}"));
            UiError::new("bad_audio", "Не удалось подготовить аудиозапись к отправке")
        })?;
        controller
            .direct_command(
                "voice_bridge",
                "upload_chunk",
                json!({
                    "upload_id": upload_id,
                    "index": idx,
                    "total": total,
                    "data_b64": chunk_str,
                }),
            )
            .await?;
    }
    let mut payload = json!({ "upload_id": upload_id });
    if let Some(lang) = clean_lang {
        payload["language"] = json!(lang);
    }
    controller.direct_command("voice_bridge", "transcribe", payload).await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test(start_paused = true)]
    async fn missing_samples_reset_once_and_the_next_recording_sample_resumes_delivery() {
        let (microphone, samples) = mpsc::channel(1);
        let (output, mut levels) = mpsc::unbounded_channel();
        let worker = tokio::spawn(forward_levels(samples, move |level| output.send(level).unwrap()));
        for _ in 0..3 {
            microphone.send(0.7).await.unwrap();
            assert_eq!(levels.recv().await, Some(0.7));
            tokio::time::sleep(MIC_LEVEL_TIMEOUT / 2).await;
        }
        assert_eq!(
            tokio::time::timeout(MIC_LEVEL_TIMEOUT * 3, levels.recv())
                .await
                .unwrap(),
            Some(0.0)
        );
        assert!(
            tokio::time::timeout(MIC_LEVEL_TIMEOUT * 2, levels.recv())
                .await
                .is_err()
        );
        microphone.send(0.8).await.unwrap();
        assert_eq!(levels.recv().await, Some(0.8));
        drop(microphone);
        worker.await.unwrap();
        assert_eq!(levels.recv().await, Some(0.0));
        assert_eq!(levels.recv().await, None);
    }
}
