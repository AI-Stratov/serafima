//! Unit tests for tray icon rendering, preferences, hotkey rollback, and popover geometry.

use std::collections::HashSet;
use std::path::PathBuf;

use serde_json::json;
use tauri_plugin_global_shortcut::Shortcut;

use super::hotkey::apply_hotkey_with;
use super::sources::{gitlab_source_from, publishes_query};
use super::*;

fn temp_dir(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("serafima-tray-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

#[test]
fn partial_pref_changes_preserve_unrelated_persisted_values() {
    let dir = temp_dir("partial-prefs");
    let original = TrayPrefs {
        autostart: true,
        sound_enabled: true,
        mic_device: Some("USB Mic".into()),
        theme_palette: "custom:summer".into(),
        ..Default::default()
    };
    save_prefs(&dir, &original).unwrap();
    let mut prefs = load_prefs(&dir);
    let apply = |prefs: &mut TrayPrefs, input| {
        serde_json::from_value::<commands::SavePrefsInput>(input)
            .unwrap()
            .apply_to(prefs, true);
        save_prefs(&dir, prefs).unwrap();
        assert_eq!(load_prefs(&dir), *prefs);
    };
    apply(&mut prefs, json!({"theme": "dark"}));
    assert_eq!(
        prefs,
        TrayPrefs {
            theme: "dark".into(),
            ..original
        }
    );
    apply(&mut prefs, json!({"mic_device": null, "autostart": false}));
    assert_eq!(prefs.mic_device, None);
    assert!(!prefs.autostart);
    apply(&mut prefs, json!({"mic_device": "  USB Mic  "}));
    assert_eq!(prefs.mic_device.as_deref(), Some("USB Mic"));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn presence_renders_distinct_icons() {
    let idle = render_tray_rgba(TrayPresence::Idle);
    let thinking = render_tray_rgba(TrayPresence::Thinking);
    let attention = render_tray_rgba(TrayPresence::Attention);
    let degraded = render_tray_rgba(TrayPresence::Degraded);
    let offline = render_tray_rgba(TrayPresence::Offline);

    let expected_len = (ICON_SIZE * ICON_SIZE * 4) as usize;
    assert_eq!(idle.len(), expected_len);
    assert_ne!(idle, thinking);
    assert_ne!(idle, attention);
    assert_ne!(idle, degraded);
    assert_ne!(attention, degraded);
    assert_ne!(idle, offline);
    assert_ne!(attention, offline);
}

#[test]
fn detect_new_urgent_ids_alerts_only_after_seed_and_not_in_quiet() {
    let mut seen = HashSet::new();
    let feed1 = json!({
        "cards": [{"suggestion_id": "s1", "urgency": "urgent"}]
    });
    assert!(detect_new_urgent_ids(&mut seen, false, &feed1, false).is_empty());
    assert!(seen.contains("s1"));
    assert!(detect_new_urgent_ids(&mut seen, true, &feed1, false).is_empty());

    let feed2 = json!({
        "cards": [
            {"suggestion_id": "s1", "urgency": "urgent"},
            {"suggestion_id": "s2", "urgency": "urgent"}
        ]
    });
    assert_eq!(
        detect_new_urgent_ids(&mut seen, true, &feed2, false),
        vec!["s2".to_string()]
    );

    let feed3 = json!({
        "cards": [{"suggestion_id": "s3", "urgency": "urgent"}]
    });
    assert!(detect_new_urgent_ids(&mut seen, true, &feed3, true).is_empty());
}

#[test]
fn prefs_roundtrip_and_sanitization() {
    let dir = temp_dir("prefs");
    let defaults = load_prefs(&dir);
    assert_eq!(defaults.hotkey, default_hotkey());
    assert_eq!(defaults.theme, "auto");
    assert_eq!(defaults.theme_surface, "auto");
    assert_eq!(defaults.theme_material, prefs::PanelMaterial::Glass);
    assert_eq!(defaults.theme_palette, "default");
    assert!(!defaults.widget_enabled);
    assert_eq!(defaults.widget_size, prefs::WidgetSize::Card);

    let custom = TrayPrefs {
        hotkey: "CommandOrControl+Alt+S".into(),
        sound_enabled: true,
        autostart: true,
        theme: "dark".into(),
        theme_surface: "omarchy".into(),
        theme_material: prefs::PanelMaterial::Matte,
        theme_palette: "custom:my-theme".into(),
        quiet_until: Some("2026-11-27T10:00:00Z".into()),
        widget_enabled: true,
        widget_size: prefs::WidgetSize::Square,
        mic_device: Some("MacBook Pro Microphone".into()),
    };
    save_prefs(&dir, &custom).unwrap();
    assert_eq!(load_prefs(&dir), custom);

    std::fs::write(
        prefs_path(&dir),
        r#"{"hotkey":"","theme":"neon","theme_surface":"beos","theme_palette":"custom:../bad"}"#,
    )
    .unwrap();
    let sanitized = load_prefs(&dir);
    assert_eq!(sanitized.hotkey, default_hotkey());
    assert_eq!(sanitized.theme, "auto");
    assert_eq!(sanitized.theme_surface, "auto");
    assert_eq!(sanitized.theme_palette, "default");
    assert_eq!(sanitized.widget_size, prefs::WidgetSize::Card);
    std::fs::write(prefs_path(&dir), r#"{"theme":"dark","widget_size":"future"}"#).unwrap();
    let unknown_format = load_prefs(&dir);
    assert_eq!(unknown_format.widget_size, prefs::WidgetSize::Card);
    assert_eq!(unknown_format.theme, "dark");
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn external_url_validation_allows_http_and_https_only() {
    assert_eq!(
        validate_external_url("https://gitlab.example.com/mr/12").unwrap(),
        "https://gitlab.example.com/mr/12"
    );
    assert_eq!(
        validate_external_url("http://localhost:8080/status").unwrap(),
        "http://localhost:8080/status"
    );
    assert!(validate_external_url("file:///etc/passwd").is_err());
    assert!(validate_external_url("javascript:alert(1)").is_err());
    assert!(validate_external_url("https://").is_err());
    assert!(validate_external_url("https://bad host/x").is_err());
}

#[test]
fn blur_guard_prevents_immediate_hide_race() {
    assert!(!should_hide_on_blur(1_150, 1_000, false));
    assert!(should_hide_on_blur(1_300, 1_000, false));
    assert!(!should_hide_on_blur(2_000, 1_000, true));
    assert!(should_ignore_click_after_blur(1_080, 1_000));
    assert!(!should_ignore_click_after_blur(1_350, 1_000));
}

#[test]
fn rect_to_anchor_supports_physical_and_logical_coordinates() {
    let physical = tauri::Rect {
        position: tauri::Position::Physical(tauri::PhysicalPosition::new(1764, -32)),
        size: tauri::Size::Physical(tauri::PhysicalSize::new(68, 130)),
    };
    assert_eq!(rect_to_anchor(&physical), Some(TrayAnchor::Physical(1798, 65)));

    let logical = tauri::Rect {
        position: tauri::Position::Logical(tauri::LogicalPosition::new(1280.0, 0.0)),
        size: tauri::Size::Logical(tauri::LogicalSize::new(34.0, 28.0)),
    };
    assert_eq!(rect_to_anchor(&logical), Some(TrayAnchor::Logical(1297, 21)));

    let upper_monitor = tauri::Rect {
        position: tauri::Position::Logical(tauri::LogicalPosition::new(600.0, -1080.0)),
        size: tauri::Size::Logical(tauri::LogicalSize::new(32.0, 24.0)),
    };
    assert_eq!(rect_to_anchor(&upper_monitor), Some(TrayAnchor::Logical(616, -1062)));
}

#[test]
fn popover_origin_clamps_and_centers_upper_third_when_unanchored() {
    let (x, y) = clamp_popover_origin(Some((1900, 20)), (0, 0), (1920, 1080), (404, 540));
    assert!(x <= 1920 - 404 - 12);
    assert!(y >= 12);

    let (x2, y2) = clamp_popover_origin(Some((10, 1070)), (0, 0), (1920, 1080), (404, 540));
    assert!(x2 >= 12);
    assert!(y2 <= 1080 - 540 - 12);

    let (cx, cy) = clamp_popover_origin(None, (0, 0), (1920, 1080), (404, 540));
    assert_eq!(cx, (1920 - 404) / 2);
    assert_eq!(cy, 1080 / 6);
    // Must be centered, not pinned to the right edge
    assert!(cx + 404 < 1920 - 400);

    // Secondary monitor with negative origin (left display)
    let (sx, sy) = clamp_popover_origin(None, (-1920, 0), (1920, 1080), (404, 540));
    assert_eq!(sx, -1920 + (1920 - 404) / 2);
    assert_eq!(sy, 1080 / 6);
}

#[test]
fn resolve_popover_anchor_stays_unanchored_before_first_tray_click() {
    assert_eq!(resolve_popover_anchor(None, None), None);
    let cached = TrayAnchor::Logical(1400, 22);
    let explicit = TrayAnchor::Logical(1320, 22);
    assert_eq!(resolve_popover_anchor(None, Some(cached)), Some(cached));
    assert_eq!(resolve_popover_anchor(Some(explicit), Some(cached)), Some(explicit));
}

#[test]
fn select_monitor_index_for_point_picks_active_display() {
    let monitors = vec![
        MonitorRect {
            origin: (-1920, 0),
            size: (1920, 1080),
        },
        MonitorRect {
            origin: (0, 0),
            size: (2560, 1440),
        },
    ];
    assert_eq!(select_monitor_index_for_point(&monitors, (-500, 400)), Some(0));
    assert_eq!(select_monitor_index_for_point(&monitors, (1200, 600)), Some(1));
    assert_eq!(select_monitor_index_for_point(&monitors, (5000, 5000)), None);
}

#[test]
fn diagnostics_ring_buffer_bounds_entries_and_clears() {
    let dir = temp_dir("diagnostics");
    let rt = TrayRuntime::new(dir.clone());
    for i in 0..50 {
        rt.record_diagnostic("feed", "timeout", &format!("err-{i}"));
    }
    let snap = rt.diagnostics_snapshot();
    assert_eq!(snap.len(), 40);
    assert_eq!(snap.first().unwrap().detail, "err-10");
    assert_eq!(snap.last().unwrap().detail, "err-49");
    rt.clear_diagnostics();
    assert!(rt.diagnostics_snapshot().is_empty());
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn build_action_gate_request_matches_wire_contract_and_omits_nulls() {
    let preview = build_action_gate_request(&ActionGateInput {
        source_kind: "jira".into(),
        action_kind: "issue_comment".into(),
        operation: "preview".into(),
        target: "SIG-1692".into(),
        body: Some("Проверю после созвона".into()),
        project_key: Some("SIG".into()),
        ..ActionGateInput::default()
    })
    .unwrap();
    assert_eq!(preview.0, "jira");
    assert_eq!(preview.1, "add_comment");
    let obj = preview.2.as_object().unwrap();
    assert_eq!(obj["operation"], "preview");
    assert_eq!(obj["issue_key"], "SIG-1692");
    assert_eq!(obj["body"], "Проверю после созвона");
    assert_eq!(obj["project_key"], "SIG");
    assert!(!obj.contains_key("preview_token"));
    assert!(!obj.contains_key("content_hash"));
    assert!(!obj.contains_key("rewrite_instruction"));
    assert!(!obj.contains_key("emoji"));

    let mut rewrite_input = ActionGateInput {
        source_kind: "gitlab".into(),
        action_kind: "mr_comment".into(),
        operation: "rewrite".into(),
        target: "https://git.example/team/app/-/merge_requests/12".into(),
        preview_token: Some("ag_tok_1".into()),
        rewrite_instruction: Some("короче".into()),
        ..ActionGateInput::default()
    };
    let rewrite = build_action_gate_request(&rewrite_input).unwrap();
    rewrite_input.action_kind = "mr_react".into();
    assert_eq!(
        build_action_gate_request(&rewrite_input).unwrap_err().code,
        "unsupported"
    );
    assert_eq!(rewrite.0, "gitlab");
    assert_eq!(rewrite.1, "mr_comment");
    let robj = rewrite.2.as_object().unwrap();
    assert_eq!(robj["preview_token"], "ag_tok_1");
    assert_eq!(robj["rewrite_instruction"], "короче");
    assert!(!robj.contains_key("body"));
    assert!(!robj.contains_key("project_key"));

    let valid_hash = "a".repeat(64);
    let confirm = build_action_gate_request(&ActionGateInput {
        source_kind: "gitlab".into(),
        action_kind: "mr_react".into(),
        operation: "confirm".into(),
        target: "https://git.example/team/app/-/merge_requests/12".into(),
        emoji: Some("thumbsup".into()),
        preview_token: Some("ag_tok_2".into()),
        content_hash: Some(valid_hash.clone()),
        ..ActionGateInput::default()
    })
    .unwrap();
    assert_eq!(confirm.0, "gitlab");
    assert_eq!(confirm.1, "mr_react");
    let cobj = confirm.2.as_object().unwrap();
    assert_eq!(cobj["operation"], "confirm");
    assert_eq!(cobj["preview_token"], "ag_tok_2");
    assert_eq!(cobj["content_hash"], valid_hash);
    assert_eq!(cobj["emoji"], "thumbsup");

    // Confirm without valid 64-hex hash must fail before RPC
    let bad_confirm = build_action_gate_request(&ActionGateInput {
        source_kind: "jira".into(),
        action_kind: "issue_comment".into(),
        operation: "confirm".into(),
        target: "SIG-1".into(),
        body: Some("hi".into()),
        preview_token: Some("ag_tok_3".into()),
        content_hash: Some("not-a-sha256".into()),
        ..ActionGateInput::default()
    });
    assert_eq!(bad_confirm.unwrap_err().code, "content_hash_mismatch");

    // Cancel requires preview_token
    let cancel = build_action_gate_request(&ActionGateInput {
        source_kind: "jira".into(),
        action_kind: "issue_comment".into(),
        operation: "cancel".into(),
        target: "SIG-1".into(),
        preview_token: Some("ag_tok_4".into()),
        ..ActionGateInput::default()
    })
    .unwrap();
    assert_eq!(cancel.2["operation"], "cancel");
    assert_eq!(cancel.2["preview_token"], "ag_tok_4");

    // Sentry issue update preview + confirm + invalid status guard
    let sentry_preview = build_action_gate_request(&ActionGateInput {
        source_kind: "sentry".into(),
        action_kind: "issue_update".into(),
        operation: "preview".into(),
        target: "4291".into(),
        status: Some("resolved".into()),
        assigned_to: Some("dev@example.org".into()),
        project_key: Some("acme".into()),
        ..ActionGateInput::default()
    })
    .unwrap();
    assert_eq!(sentry_preview.0, "sentry");
    assert_eq!(sentry_preview.1, "update_issue");
    assert_eq!(sentry_preview.2["issue_id"], "4291");
    assert_eq!(sentry_preview.2["status"], "resolved");
    assert_eq!(sentry_preview.2["assigned_to"], "dev@example.org");
    assert_eq!(sentry_preview.2["project_key"], "acme");

    let sentry_bad = build_action_gate_request(&ActionGateInput {
        source_kind: "sentry".into(),
        action_kind: "update_issue".into(),
        operation: "preview".into(),
        target: "4291".into(),
        status: Some("closed".into()),
        ..ActionGateInput::default()
    });
    assert_eq!(sentry_bad.unwrap_err().code, "bad_request");

    let sentry_empty = build_action_gate_request(&ActionGateInput {
        source_kind: "sentry".into(),
        action_kind: "issue_update".into(),
        operation: "preview".into(),
        target: "4291".into(),
        ..ActionGateInput::default()
    });
    assert_eq!(sentry_empty.unwrap_err().code, "bad_request");
}

#[test]
fn managed_status_requires_a_published_connection_or_an_older_profile_entry() {
    let mut catalog = crate::ui::bindings::CatalogState {
        value: json!({"ui_queries":[{"instance_id":"jira","local_id":"connection"}]}),
        revision: "r1".into(),
        instance_ids: vec!["jira".into(), "gitlab".into()],
    };
    assert!(publishes_query(&catalog, "jira", "connection"));
    assert!(!publishes_query(&catalog, "gitlab", "connection"));
    assert!(!publishes_query(&catalog, "jira", "watch_status"));
    catalog.value = json!({});
    assert!(publishes_query(&catalog, "gitlab", "connection"));
    assert!(!publishes_query(&catalog, "telegram", "connection"));
}

#[test]
fn gitlab_source_from_builds_watch_url_and_defaults_gw1() {
    let conn = Ok(json!({
        "configured": true,
        "instance_url": "https://git.example.ru",
        "resource_revision": "g2",
    }));
    let watch = Ok(json!({
        "enabled": true,
        "reason_code": "account_changed",
        "project": {
            "instance_url": "https://git.example.ru/",
            "path_with_namespace": "team/service",
            "project_id": 42,
        }
    }));
    let source = gitlab_source_from(conn, watch);
    assert_eq!(source["watch"]["url"], "https://git.example.ru/team/service");
    assert_eq!(source["watch"]["resource_revision"], "gw1");
    assert_eq!(source["watch"]["reason_code"], "account_changed");
}

#[test]
fn default_hotkey_is_alt_space_and_valid_shortcut() {
    assert_eq!(default_hotkey(), "Alt+Space");
    assert!("Alt+Space".parse::<Shortcut>().is_ok());
}

#[test]
fn apply_hotkey_with_rolls_back_on_conflict_without_raw_driver_leak() {
    let mut unregistered = false;
    let mut attempts = Vec::new();
    let state = apply_hotkey_with(
        Some("Alt+Space".into()),
        "CommandOrControl+Shift+V",
        |sc| {
            attempts.push(sc.to_string());
            if sc == "CommandOrControl+Shift+V" {
                Err("RegisterEventHotKey failed (-9878)".into())
            } else {
                Ok(())
            }
        },
        || {
            unregistered = true;
        },
    )
    .unwrap();

    assert!(unregistered);
    assert_eq!(attempts, vec!["CommandOrControl+Shift+V", "Alt+Space"]);
    assert_eq!(state.requested, "CommandOrControl+Shift+V");
    assert_eq!(state.active.as_deref(), Some("Alt+Space"));
    let conflict = state.conflict.as_deref().unwrap_or("");
    assert!(conflict.contains("занято"));
    assert!(!conflict.contains("-9878"));
}

#[test]
fn runtime_pin_preserves_settings_pin_when_mic_stops() {
    let dir = temp_dir("pinned");
    let rt = TrayRuntime::new(dir.clone());
    assert!(!rt.is_pinned());
    rt.set_settings_pinned(true);
    assert!(rt.is_pinned());
    rt.set_mic_pinned(true);
    assert!(rt.is_pinned());
    rt.set_mic_pinned(false);
    assert!(rt.is_pinned());
    rt.set_settings_pinned(false);
    assert!(!rt.is_pinned());
    let _ = std::fs::remove_dir_all(&dir);
}
