//! Standalone OS tray and hotkey popover launcher for personal Serafima.

use std::path::{Path, PathBuf};

use serafima_desktop::ui::config::{ENV_VAR, UiConfig};
use serafima_desktop::ui::controller::Controller;
use serafima_desktop::ui::tray;

fn parse_args(args: &[String]) -> Result<(Option<String>, bool), String> {
    let mut config_path: Option<String> = None;
    let mut check_only = false;
    let mut rest = args;
    while !rest.is_empty() {
        match rest {
            [flag, path, tail @ ..] if flag == "--config" => {
                config_path = Some(path.clone());
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--check-config" => {
                check_only = true;
                rest = tail;
            }
            [unknown, ..] => {
                return Err(format!("неизвестный аргумент {unknown}"));
            }
            [] => break,
        }
    }
    Ok((config_path, check_only))
}

fn discover_remote_config(app_support: &Path) -> Option<(PathBuf, bool)> {
    let tray_dir = app_support.join("dev.serafima.tray");
    let tray_remote = tray_dir.join("remote.json");
    if tray_remote.is_file() {
        return Some((tray_remote, false));
    }
    let Ok(entries) = std::fs::read_dir(app_support) else {
        return None;
    };
    let mut candidates: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let name = entry.file_name();
            let name_str = name.to_str()?;
            if !name_str.starts_with("dev.serafima") && !name_str.contains(".serafima.") {
                return None;
            }
            let candidate = entry.path().join("remote.json");
            candidate.is_file().then_some(candidate)
        })
        .collect();
    candidates.sort();
    candidates.into_iter().next().map(|p| (p, true))
}

fn app_support_dir_with(home: &Path, app_data: Option<&Path>) -> PathBuf {
    #[cfg(target_os = "macos")]
    {
        let _ = app_data;
        home.join("Library").join("Application Support")
    }
    #[cfg(target_os = "windows")]
    {
        if let Some(dir) = app_data.filter(|p| !p.as_os_str().is_empty()) {
            return dir.to_path_buf();
        }
        home.join("AppData").join("Roaming")
    }
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    {
        let _ = app_data;
        home.join(".config")
    }
}

fn load_tray_config_with(
    config_path: Option<&str>,
    env_value: Option<&str>,
    home: Option<&Path>,
    app_data: Option<&Path>,
) -> Result<UiConfig, String> {
    if let Some(path) = config_path {
        return UiConfig::load_for_tray(Path::new(path));
    }
    if let Some(raw) = env_value {
        let trimmed = raw.trim();
        if !trimmed.is_empty() {
            return UiConfig::load_for_tray(Path::new(trimmed));
        }
    }
    if let Some(home_dir) = home {
        let support = app_support_dir_with(home_dir, app_data);
        if let Some((path, shared_bundle)) = discover_remote_config(&support) {
            let mut cfg = UiConfig::load_for_tray(&path)?;
            if shared_bundle {
                // Keep tray leases/prefs isolated from serafima-remote's DirLock.
                cfg.data_dir = support.join("dev.serafima.tray").join("state");
            }
            return Ok(cfg);
        }
    }
    Err(format!(
        "не найден remote.json рабочего сервера; укажите --config <path> или {ENV_VAR}"
    ))
}

fn load_tray_config(config_path: Option<&str>) -> Result<UiConfig, String> {
    let env_val = std::env::var(ENV_VAR).ok();
    #[cfg(target_os = "windows")]
    let home = std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from);
    #[cfg(not(target_os = "windows"))]
    let home = std::env::var_os("HOME").map(PathBuf::from);
    let app_data = std::env::var_os("APPDATA").map(PathBuf::from);
    load_tray_config_with(config_path, env_val.as_deref(), home.as_deref(), app_data.as_deref())
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (config_arg, check_only) = match parse_args(&args) {
        Ok(parsed) => parsed,
        Err(err) => {
            eprintln!("{err}");
            std::process::exit(2);
        }
    };

    let config = match load_tray_config(config_arg.as_deref()) {
        Ok(cfg) => cfg,
        Err(err) => {
            eprintln!("serafima-tray: {err}");
            std::process::exit(1);
        }
    };

    if check_only {
        println!(
            "{}",
            serde_json::json!({
                "ok": true,
                "server_id": config.server_id,
                "product_profile_id": config.product_profile_id,
                "data_dir": config.data_dir,
            })
        );
        return;
    }

    let controller = match Controller::start_with_profile(config, "{}") {
        Ok(ctrl) => ctrl,
        Err(err) => {
            eprintln!("serafima-tray: {err}");
            std::process::exit(1);
        }
    };

    if let Err(err) = tray::run(controller, tauri::generate_context!("./tray-tauri/tauri.conf.json")) {
        eprintln!("serafima-tray: {err}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_args_accepts_config_and_check_flag() {
        let args = vec![
            "--config".to_string(),
            "/tmp/tray.json".to_string(),
            "--check-config".to_string(),
        ];
        let (path, check) = parse_args(&args).expect("args parse");
        assert_eq!(path.as_deref(), Some("/tmp/tray.json"));
        assert!(check);
    }

    #[test]
    fn parse_args_rejects_unknown_flag() {
        let err = parse_args(&["--bogus".to_string()]).unwrap_err();
        assert!(err.contains("--bogus"));
    }

    #[test]
    fn app_support_dir_returns_non_empty_path() {
        let root = Path::new("/tmp/serafima-home");
        let support = app_support_dir_with(root, None);
        assert!(support.components().count() >= 2);
    }

    #[test]
    fn auto_discovery_reuses_working_remote_with_isolated_tray_state() {
        let root = std::env::temp_dir().join(format!("serafima-tray-autodiscover-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let support = app_support_dir_with(&root, None);
        let remote_bundle = support.join("dev.serafima.remote");
        std::fs::create_dir_all(&remote_bundle).unwrap();
        let remote_json = serde_json::json!({
            "server_id": "pi-working",
            "url": "wss://127.0.0.1:8443/ui/v1/ws",
            "fingerprint": "a".repeat(64),
            "token_file": "/tmp/pi-token",
            "data_dir": "/tmp/pi-remote-state",
            "product_profile_id": "ui-remote"
        });
        std::fs::write(remote_bundle.join("remote.json"), remote_json.to_string()).unwrap();

        let cfg = load_tray_config_with(None, None, Some(&root), None).unwrap();
        assert_eq!(cfg.server_id, "pi-working");
        assert_eq!(cfg.data_dir, support.join("dev.serafima.tray").join("state"));
        let _ = std::fs::remove_dir_all(&root);
    }
}
