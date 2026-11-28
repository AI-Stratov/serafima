use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, PoisonError};

use serde::{Deserialize, Serialize};

const FILE: &str = "client.json";

const TOKEN: &str = "client.token";

#[derive(Debug, Default, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Settings {
    #[serde(default)]
    pub url: String,

    #[serde(default)]
    pub fingerprint: String,

    #[serde(default)]
    pub autostart_offered: bool,

    #[serde(default)]
    pub avatar: Option<(i32, i32)>,
    #[serde(default)]
    pub avatar_hidden: bool,
    #[serde(default)]
    pub mic: Mic,

    #[serde(default)]
    pub mic_granted: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Mic {
    #[serde(default)]
    pub device: Option<String>,

    #[serde(default = "auto")]
    pub language: String,

    #[serde(default = "yes")]
    pub hold: bool,
}

fn auto() -> String {
    "auto".into()
}

fn yes() -> bool {
    true
}

impl Default for Mic {
    fn default() -> Self {
        Self {
            device: None,
            language: auto(),
            hold: true,
        }
    }
}

impl Mic {
    pub fn check(&self) -> Result<(), String> {
        match self.language.as_str() {
            "auto" | "ru" => Ok(()),
            other => Err(format!("Языка {other} нет: авто или русский.")),
        }
    }
}

impl Settings {
    fn read(dir: &Path) -> std::io::Result<Option<Settings>> {
        let raw = match std::fs::read_to_string(path(dir)) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Some(Settings::default())),
            raw => raw?,
        };
        Ok(serde_json::from_str(&raw)
            .inspect_err(|e| eprintln!("настройки клиента не читаются: {e}"))
            .ok())
    }

    pub fn load(dir: &Path) -> Settings {
        Settings::read(dir).ok().flatten().unwrap_or_default()
    }

    pub fn update(dir: &Path, change: impl FnOnce(&mut Settings)) -> Result<(), String> {
        let _held = writing();
        let read = Settings::read(dir).map_err(|e| format!("настройки клиента не читаются: {e}"))?;
        let mut s = match read {
            Some(s) => s,
            None => {
                std::fs::rename(path(dir), path(dir).with_extension("json.bad"))
                    .map_err(|e| format!("неразборчивые настройки клиента не отложились: {e}"))?;
                Settings::default()
            }
        };
        change(&mut s);
        std::fs::create_dir_all(dir).map_err(|e| format!("папка настроек: {e}"))?;
        let raw = serde_json::to_string_pretty(&s).map_err(|e| e.to_string())?;
        replace(&path(dir), &raw, 0o644).map_err(|e| format!("настройки не записались: {e}"))
    }

    pub fn check(&self) -> Result<(), String> {
        if !self.url.starts_with("wss://") {
            return Err("Адрес начинается с wss:// - сервер принимает клиентов только по TLS.".into());
        }
        if self.fingerprint.trim().is_empty() {
            return Ok(());
        }
        serafima_protocol::pin::client_config(&self.fingerprint)
            .map(|_| ())
            .map_err(|e| format!("Отпечаток: {e}"))
    }

    pub fn same_server(&self, url: &str) -> bool {
        matches!((place(&self.url), place(url)), (Some(a), Some(b)) if a == b)
    }
}

fn place(url: &str) -> Option<(String, u16)> {
    let (scheme, rest) = url.split_once("://")?;
    let authority = rest.split(['/', '?', '#']).next()?;
    let authority = authority.rsplit_once('@').map_or(authority, |(_, host)| host);
    let (host, port) = match authority.strip_prefix('[') {
        Some(v6) => {
            let (host, after) = v6.split_once(']')?;
            (host, after.strip_prefix(':'))
        }
        None => match authority.split_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (authority, None),
        },
    };
    let port = match port {
        Some(port) => port.parse().ok()?,
        None if scheme.eq_ignore_ascii_case("ws") => 80,
        None => 443,
    };
    (!host.is_empty()).then(|| (host.to_ascii_lowercase(), port))
}

fn writing() -> MutexGuard<'static, ()> {
    static WRITING: Mutex<()> = Mutex::new(());
    WRITING.lock().unwrap_or_else(PoisonError::into_inner)
}

pub fn save_connection(dir: &Path, url: &str, fingerprint: &str, token: &str) -> Result<(), String> {
    let s = Settings {
        url: url.trim().to_string(),
        fingerprint: fingerprint.trim().to_string(),
        ..Settings::default()
    };
    s.check()?;
    let before = self::token(dir);
    let fresh = !token.trim().is_empty();
    if fresh {
        set_token(dir, token)?;
    } else if before.is_none() {
        return Err("Нужен токен клиента: он внутри ключа связи (на сервере: sudo serafima pair).".into());
    } else if !Settings::load(dir).same_server(&s.url) {
        return Err("Адрес сервера другой: вставь токен клиента для него. Он внутри ключа связи (на сервере: sudo serafima pair).".into());
    }
    let saved = Settings::update(dir, |cur| {
        cur.url = s.url;
        cur.fingerprint = s.fingerprint;
    });
    if let (Err(why), true) = (&saved, fresh) {
        let back = match before {
            Some(old) => set_token(dir, &old),
            None => {
                let _held = writing();
                std::fs::remove_file(dir.join(TOKEN)).map_err(|e| e.to_string())
            }
        };
        if let Err(e) = back {
            return Err(format!("{why}; прежний токен не вернулся: {e}"));
        }
    }
    saved
}

fn path(dir: &Path) -> PathBuf {
    dir.join(FILE)
}

pub fn token(dir: &Path) -> Option<String> {
    let token = std::fs::read_to_string(dir.join(TOKEN)).ok()?;
    let token = token.trim();
    (!token.is_empty()).then(|| token.to_string())
}

pub fn set_token(dir: &Path, token: &str) -> Result<(), String> {
    let _held = writing();
    std::fs::create_dir_all(dir).map_err(|e| format!("папка настроек: {e}"))?;
    replace(&dir.join(TOKEN), token.trim(), 0o600).map_err(|e| format!("токен не сохранился: {e}"))
}

fn replace(path: &Path, text: &str, mode: u32) -> std::io::Result<()> {
    use std::io::Write;
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(".tmp");
    let tmp = PathBuf::from(tmp);
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        options.mode(mode);
        let mut file = options.open(&tmp)?;
        file.set_permissions(std::fs::Permissions::from_mode(mode))?;
        file.write_all(text.as_bytes())?;
        file.sync_all()?;
    }
    #[cfg(not(unix))]
    {
        let _ = mode;
        let mut file = options.open(&tmp)?;
        file.write_all(text.as_bytes())?;
        file.sync_all()?;
    }
    std::fs::rename(&tmp, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_microphone_holds_by_default_and_old_files_still_read() {
        let old: Settings = serde_json::from_str(r#"{"url":"wss://pi:7878/ws"}"#).unwrap();
        assert_eq!(old.mic, Mic::default());
        assert!(old.mic.hold && old.mic.device.is_none() && old.mic.language == "auto");
        let partial: Settings = serde_json::from_str(r#"{"mic":{"device":"AirPods"}}"#).unwrap();
        assert!(partial.mic.hold, "без поля - держать");
        assert!(Mic::default().check().is_ok());
        assert!(
            Mic {
                language: "en".into(),
                ..Mic::default()
            }
            .check()
            .is_err()
        );
    }

    #[test]
    fn settings_round_trip_and_are_checked_before_saving() {
        let dir = std::env::temp_dir().join(format!("serafima-client-{}", std::process::id()));
        assert_eq!(Settings::load(&dir), Settings::default());
        let s = Settings {
            url: "ws://pi:7878/ws".into(),
            fingerprint: "ab".into(),
            autostart_offered: true,
            avatar: Some((10, 20)),
            avatar_hidden: true,
            mic: Mic {
                device: Some("AirPods".into()),
                language: "ru".into(),
                hold: false,
            },
            mic_granted: true,
        };
        assert!(s.check().unwrap_err().contains("wss://"));
        let s = Settings {
            url: "wss://pi:7878/ws".into(),
            ..s
        };
        assert!(s.check().unwrap_err().starts_with("Отпечаток"));
        let by_ca = Settings {
            fingerprint: String::new(),
            ..s.clone()
        };
        assert!(by_ca.check().is_ok());
        let saved = s.clone();
        Settings::update(&dir, move |cur| *cur = saved).unwrap();
        assert_eq!(Settings::load(&dir), s);
        Settings::update(&dir, |cur| cur.avatar = None).unwrap();
        assert_eq!(Settings::load(&dir).url, s.url);
        assert_eq!(token(&dir), None);
        set_token(&dir, " t0k\n").unwrap();
        assert_eq!(token(&dir).as_deref(), Some("t0k"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(dir.join(TOKEN)).unwrap().permissions().mode();
            assert_eq!(mode & 0o777, 0o600);
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn token_and_settings_saved_at_once_do_not_mix() {
        let dir = std::env::temp_dir().join(format!("serafima-race-{}", std::process::id()));
        Settings::update(&dir, |s| s.url = "wss://pi:7878/ws".into()).unwrap();
        let moving = {
            let dir = dir.clone();
            std::thread::spawn(move || {
                for x in 0..50 {
                    Settings::update(&dir, |s| s.avatar = Some((x, x))).unwrap();
                }
            })
        };
        for _ in 0..50 {
            set_token(&dir, "t0k").unwrap();
        }
        moving.join().unwrap();
        assert_eq!(token(&dir).as_deref(), Some("t0k"));
        assert_eq!(Settings::load(&dir).url, "wss://pi:7878/ws");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_saved_token_goes_only_to_the_same_host() {
        let s = Settings {
            url: "wss://Pi.local:7878/ws".into(),
            ..Settings::default()
        };
        assert!(s.same_server("wss://pi.local:7878/other"));
        assert!(!s.same_server("wss://pi.local:9000/ws"));
        assert!(!s.same_server("wss://pi.lokal:7878/ws"));
        assert!(!s.same_server("wss://evil.example?pi.local"));
        assert!(!s.same_server("wss://pi.local@evil.example/ws"));
        let v6 = Settings {
            url: "wss://[fe80::1]:7878/ws".into(),
            ..Settings::default()
        };
        assert!(v6.same_server("wss://[FE80::1]:7878/ws"));
        assert!(!v6.same_server("wss://[FE80::1]/ws"));
        assert!(!v6.same_server("wss://[fe80::2]:7878/ws"));
        let default_port = Settings {
            url: "wss://pi.local/ws".into(),
            ..Settings::default()
        };
        assert!(default_port.same_server("wss://pi.local:443/ws"));
        assert!(!Settings::default().same_server("wss://pi.local:7878/ws"));
    }

    #[test]
    fn a_connection_is_saved_whole_or_not_at_all() {
        let dir = std::env::temp_dir().join(format!("serafima-save-{}", std::process::id()));
        let (pi, other) = ("wss://pi.local:7878/ws", "wss://evil.example:7878/ws");
        assert!(save_connection(&dir, pi, "", "").unwrap_err().contains("Нужен токен"));
        save_connection(&dir, pi, "", "old").unwrap();
        save_connection(&dir, pi, "", "").unwrap();
        assert_eq!(token(&dir).as_deref(), Some("old"));

        assert!(
            save_connection(&dir, other, "", "")
                .unwrap_err()
                .contains("Адрес сервера другой")
        );
        assert_eq!(
            (Settings::load(&dir).url.as_str(), token(&dir).as_deref()),
            (pi, Some("old"))
        );

        std::fs::remove_file(path(&dir)).unwrap();
        std::fs::create_dir(path(&dir)).unwrap();
        assert!(save_connection(&dir, other, "", "new").is_err());
        assert_eq!(token(&dir).as_deref(), Some("old"));
        std::fs::remove_file(dir.join(TOKEN)).unwrap();
        assert!(save_connection(&dir, other, "", "new").is_err());
        assert_eq!(token(&dir), None);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn unreadable_settings_are_put_aside_not_overwritten() {
        let dir = std::env::temp_dir().join(format!("serafima-bad-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(path(&dir), "{\"url\": \"wss://pi").unwrap();
        Settings::update(&dir, |s| s.avatar = Some((1, 2))).unwrap();
        assert_eq!(
            std::fs::read_to_string(dir.join("client.json.bad")).unwrap(),
            "{\"url\": \"wss://pi"
        );
        assert_eq!(Settings::load(&dir).avatar, Some((1, 2)));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_hidden_avatar_stays_hidden_after_restart_and_old_files_show_it() {
        let dir = std::env::temp_dir().join(format!("serafima-hidden-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(path(&dir), r#"{"url": "wss://pi:7878/ws", "avatar": [1, 2]}"#).unwrap();
        assert!(!Settings::load(&dir).avatar_hidden);
        Settings::update(&dir, |s| s.avatar_hidden = true).unwrap();
        Settings::update(&dir, |s| s.avatar = Some((3, 4))).unwrap();
        let s = Settings::load(&dir);
        assert!(s.avatar_hidden);
        assert_eq!(s.url, "wss://pi:7878/ws");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
