//! Per-window visibility and shared local voice state for the tray indicators.

use serde::Serialize;
use tauri::{AppHandle, Emitter, State, WebviewWindow};

use super::TrayRuntime;
use super::window::{POPOVER_LABEL, WIDGET_LABEL};

const SURFACE_EVENT: &str = "tray://surface";

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum VoicePhase {
    #[default]
    Idle,
    Recording,
    Transcribing,
}

#[derive(Clone, Copy, Serialize)]
pub(super) struct SurfaceSnapshot {
    revision: u64,
    visible: bool,
    voice: VoicePhase,
    level: f32,
}

#[derive(Default)]
pub(super) struct Surfaces {
    popover_visible: bool,
    widget_visible: bool,
    revision: u64,
    session: Option<u64>,
    voice: VoicePhase,
    level: f32,
}

impl Surfaces {
    pub(super) fn popover_visible(&self) -> bool {
        self.popover_visible
    }

    fn snapshot(&self, label: &str) -> SurfaceSnapshot {
        SurfaceSnapshot {
            revision: self.revision,
            visible: match label {
                POPOVER_LABEL => self.popover_visible,
                WIDGET_LABEL => self.widget_visible,
                _ => false,
            },
            voice: self.voice,
            level: self.level,
        }
    }

    fn set_visible(&mut self, label: &str, visible: bool) -> Option<SurfaceSnapshot> {
        let current = match label {
            POPOVER_LABEL => &mut self.popover_visible,
            WIDGET_LABEL => &mut self.widget_visible,
            _ => return None,
        };
        if *current == visible {
            return None;
        }
        *current = visible;
        self.revision += 1;
        Some(self.snapshot(label))
    }

    fn set_voice(&mut self, session: u64, voice: VoicePhase) -> bool {
        if voice != VoicePhase::Recording && self.session != Some(session) {
            return false;
        }
        self.session = (voice != VoicePhase::Idle).then_some(session);
        self.voice = voice;
        self.level = 0.0;
        true
    }

    fn set_level(&mut self, session: u64, level: f32) -> bool {
        if self.session != Some(session) || self.voice != VoicePhase::Recording || self.level == level {
            return false;
        }
        self.level = level;
        true
    }
}

pub(super) fn set_visible(app: &AppHandle, runtime: &TrayRuntime, label: &str, visible: bool) {
    let snapshot = runtime.surfaces.lock().unwrap().set_visible(label, visible);
    if let Some(value) = snapshot {
        let _ = app.emit_to(label, SURFACE_EVENT, value);
    }
}

fn publish_voice(app: &AppHandle, runtime: &TrayRuntime, update: impl FnOnce(&mut Surfaces) -> bool) {
    let targets = {
        let mut surfaces = runtime.surfaces.lock().unwrap();
        if !update(&mut surfaces) {
            return;
        }
        surfaces.revision += 1;
        [POPOVER_LABEL, WIDGET_LABEL].map(|label| (label, surfaces.snapshot(label)))
    };
    for (label, snapshot) in targets {
        if snapshot.visible {
            let _ = app.emit_to(label, SURFACE_EVENT, snapshot);
        }
    }
}

pub(super) fn set_voice(app: &AppHandle, runtime: &TrayRuntime, session: u64, phase: VoicePhase) {
    publish_voice(app, runtime, |surfaces| surfaces.set_voice(session, phase));
}

pub(super) fn set_level(app: &AppHandle, runtime: &TrayRuntime, session: u64, level: f32) {
    publish_voice(app, runtime, |surfaces| surfaces.set_level(session, level));
}

#[tauri::command]
pub(super) fn ui_tray_surface(window: WebviewWindow, runtime: State<'_, TrayRuntime>) -> SurfaceSnapshot {
    runtime.surfaces.lock().unwrap().snapshot(window.label())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_late_sample_or_transcription_cannot_restore_a_finished_recording() {
        let mut surfaces = Surfaces::default();
        surfaces.set_voice(1, VoicePhase::Recording);
        assert!(surfaces.set_level(1, 0.8));
        surfaces.set_voice(1, VoicePhase::Transcribing);
        assert!(!surfaces.set_level(1, 0.9));
        surfaces.set_voice(2, VoicePhase::Recording);
        assert!(!surfaces.set_voice(1, VoicePhase::Idle));
        assert!(surfaces.set_level(2, 0.5));
        let widget = surfaces.set_visible(WIDGET_LABEL, true).unwrap();
        assert_eq!(widget.voice, VoicePhase::Recording);
        assert_eq!(widget.level, 0.5);
        assert!(!surfaces.snapshot(POPOVER_LABEL).visible);
    }
}
