//! Local microphone recording lifecycle and chunked STT transcription IPC.

use std::sync::atomic::{AtomicBool, Ordering};

use base64::Engine as _;
use serde_json::{Value, json};
use tauri::{AppHandle, Emitter, Manager, State};

use super::window::POPOVER_LABEL;
use super::{TrayRuntime, debug_log};
use crate::ui::UiError;
use crate::ui::controller::Controller;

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
pub async fn ui_tray_mic_start(app: AppHandle, runtime: State<'_, TrayRuntime>) -> Result<(), UiError> {
    if runtime
        .mic_starting
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Err(UiError::new("mic_busy", "Микрофон уже запускается"));
    }
    let _guard = MicStartGuard(&runtime.mic_starting);
    if runtime.recorder.lock().unwrap().busy() {
        return Err(UiError::new("mic_busy", "Запись уже идёт"));
    }
    let device = runtime.prefs.lock().unwrap().mic_device.clone();
    let mark = runtime.recorder.lock().unwrap().mark();
    let ended_app = app.clone();
    let recorder = tokio::task::spawn_blocking(move || {
        crate::mic::Recorder::start_without_level(device.as_deref(), move || {
            let rt = ended_app.state::<TrayRuntime>();
            if rt.recorder.lock().unwrap().take_own(mark).is_some() {
                rt.set_mic_pinned(false);
                let _ = ended_app.emit_to(POPOVER_LABEL, "tray://mic-ended", json!({}));
            }
        })
    })
    .await
    .map_err(|e| {
        debug_log(&format!("mic start join: {e}"));
        UiError::new("mic_unavailable", "Не удалось запустить запись с микрофона")
    })?
    .map_err(|e| sanitize_mic_error(Some(&runtime), e))?;
    let mut slot = runtime.recorder.lock().unwrap();
    if slot.busy() {
        drop(slot);
        std::thread::spawn(move || {
            let _ = recorder.finish();
        });
        return Err(UiError::new("mic_busy", "Запись уже идёт"));
    }
    slot.put(mark, recorder);
    runtime.set_mic_pinned(true);
    Ok(())
}

#[tauri::command]
pub fn ui_tray_mic_cancel(runtime: State<'_, TrayRuntime>) {
    let existing = runtime.recorder.lock().unwrap().take();
    if let Some(rec) = existing {
        std::thread::spawn(move || {
            let _ = rec.finish();
        });
    }
    runtime.set_mic_pinned(false);
}

#[tauri::command]
pub async fn ui_tray_mic_stop_and_transcribe(
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    language: Option<String>,
) -> Result<Value, UiError> {
    let existing = runtime.recorder.lock().unwrap().take();
    runtime.set_mic_pinned(false);
    let Some(rec) = existing else {
        return Err(UiError::new("mic_not_recording", "Запись не была запущена"));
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
