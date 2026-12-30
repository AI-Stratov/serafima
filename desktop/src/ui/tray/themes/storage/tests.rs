//! Regression tests for theme identity, persisted choices, and failed filesystem operations.

use super::*;
use crate::ui::tray::prefs::{load_prefs, prefs_path};
use crate::ui::tray::themes::{build_theme_catalog, validate_palette};

struct Sandbox(PathBuf);

impl Sandbox {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("serafima-theme-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(themes_dir(&root)).unwrap();
        Self(root)
    }

    fn theme(&self, filename: &str, id: &str, name: &str) {
        fs::write(themes_dir(&self.0).join(filename), pack(id, name)).unwrap();
    }

    fn jam_prefs(&self) -> PathBuf {
        let path = prefs_path(&self.0);
        let name = path.file_name().unwrap().to_string_lossy();
        let temporary = path.with_file_name(format!(".{name}_tmp"));
        fs::create_dir(&temporary).unwrap();
        temporary
    }
}

impl Drop for Sandbox {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn pack(id: &str, name: &str) -> String {
    serde_json::json!({ "id": id, "name": name }).to_string()
}

#[test]
fn delete_follows_the_registered_id_even_when_the_canonical_name_belongs_to_another_pack() {
    let root = Sandbox::new("registered-delete");
    root.theme("shared.json", "warm", "Warm");
    root.theme("warm.json", "cool", "Cool");
    let mut prefs = TrayPrefs::default();
    remove_theme(&root.0, &mut prefs, "warm").unwrap();
    assert!(!themes_dir(&root.0).join("shared.json").exists());
    assert_eq!(
        fs::read_to_string(themes_dir(&root.0).join("warm.json")).unwrap(),
        pack("cool", "Cool")
    );
    assert!(validate_palette(&root.0, "custom:cool").is_ok());
    assert_eq!(
        validate_palette(&root.0, "custom:warm").unwrap_err().code,
        "theme_unavailable"
    );
}

#[test]
fn import_updates_the_registered_path_and_preserves_an_unrelated_canonical_file() {
    let root = Sandbox::new("registered-import");
    root.theme("new.json", "original", "Original");
    root.theme("shared.json", "old", "Previous");
    let mut prefs = TrayPrefs {
        autostart: true,
        hotkey: "Ctrl+Shift+X".into(),
        ..TrayPrefs::default()
    };
    import_and_select(&root.0, &mut prefs, &pack("old", "Updated")).unwrap();
    assert_eq!(
        fs::read_to_string(themes_dir(&root.0).join("shared.json")).unwrap(),
        pack("old", "Updated")
    );
    assert!(!themes_dir(&root.0).join("old.json").exists());
    import_and_select(&root.0, &mut prefs, &pack("new", "New")).unwrap();
    let themes = installed_themes(&root.0);
    assert_eq!(themes["new"].pack.name, "New");
    assert_eq!(themes["original"].path, themes_dir(&root.0).join("new.json"));
    assert_eq!(
        fs::read_to_string(&themes["original"].path).unwrap(),
        pack("original", "Original")
    );
    assert_eq!(prefs.theme_palette, "custom:new");
    assert!(prefs.autostart);
    assert_eq!(prefs.hotkey, "Ctrl+Shift+X");
    assert_eq!(load_prefs(&root.0), prefs);
}

#[test]
fn anything_successfully_imported_at_the_size_limit_is_readable_on_restart() {
    let root = Sandbox::new("size-limit");
    let empty = r#"{"id":"limit","name":"Limit","description":""}"#;
    let len = MAX_THEME_FILE_BYTES - empty.len();
    let raw = empty.replace(
        r#""description":"""#,
        &format!(r#""description":"{}""#, "a".repeat(len)),
    );
    assert_eq!(raw.len(), MAX_THEME_FILE_BYTES);
    let mut prefs = TrayPrefs::default();
    let imported = import_and_select(&root.0, &mut prefs, &raw).unwrap();
    assert!(serde_json::to_vec_pretty(&imported).unwrap().len() > MAX_THEME_FILE_BYTES);
    assert!(build_theme_catalog(&root.0).custom_themes.contains(&imported));
    assert_eq!(
        fs::metadata(themes_dir(&root.0).join("limit.json")).unwrap().len(),
        raw.len() as u64
    );
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(
        import_and_select(&root.0, &mut prefs, &(raw + " ")).unwrap_err().code,
        "theme_too_large"
    );
    assert_eq!(load_prefs(&root.0).theme_palette, "custom:limit");
}

#[test]
fn failed_active_delete_can_be_retried_with_the_same_persisted_choice_and_file() {
    let root = Sandbox::new("delete-io");
    let mut prefs = TrayPrefs {
        theme_palette: "custom:warm".into(),
        ..TrayPrefs::default()
    };
    save_prefs(&root.0, &prefs).unwrap();
    root.theme("selected.json", "warm", "Warm");
    let blocked = root.jam_prefs();
    assert_eq!(remove_theme(&root.0, &mut prefs, "warm").unwrap_err().code, "prefs_io");
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "custom:warm");
    assert!(themes_dir(&root.0).join("selected.json").is_file());
    fs::remove_dir(blocked).unwrap();
    remove_theme(&root.0, &mut prefs, "warm").unwrap();
    remove_theme(&root.0, &mut prefs, "warm").unwrap();
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "default");
    assert!(!themes_dir(&root.0).join("selected.json").exists());
}

#[test]
fn failed_import_keeps_existing_contents_and_does_not_publish_a_new_pack() {
    let root = Sandbox::new("import-io");
    let mut prefs = TrayPrefs::default();
    root.theme("manual.json", "warm", "Warm");
    root.jam_prefs();
    for id in ["warm", "new"] {
        assert_eq!(
            import_and_select(&root.0, &mut prefs, &pack(id, "Changed"))
                .unwrap_err()
                .code,
            "prefs_io"
        );
    }
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "default");
    assert_eq!(
        fs::read_to_string(themes_dir(&root.0).join("manual.json")).unwrap(),
        pack("warm", "Warm")
    );
    assert!(!themes_dir(&root.0).join("new.json").exists());
}

#[test]
fn on_overwrite_failure_the_original_choice_is_restored() {
    let root = Sandbox::new("overwrite-io");
    let mut prefs = TrayPrefs::default();
    root.theme("manual.json", "warm", "Warm");
    fs::create_dir(themes_dir(&root.0).join(".manual.json_tmp")).unwrap();
    assert_eq!(
        import_and_select(&root.0, &mut prefs, &pack("warm", "Changed"))
            .unwrap_err()
            .code,
        "themes_io"
    );
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "default");
    assert_eq!(
        fs::read_to_string(themes_dir(&root.0).join("manual.json")).unwrap(),
        pack("warm", "Warm")
    );
}

#[test]
fn duplicate_local_ids_reject_selected_deletes_reimports_and_selection_without_writes() {
    let root = Sandbox::new("duplicate-id");
    root.theme("first.json", "warm", "First");
    root.theme("second.json", "warm", "Second");
    let mut prefs = TrayPrefs {
        theme_palette: "custom:warm".into(),
        ..TrayPrefs::default()
    };
    save_prefs(&root.0, &prefs).unwrap();
    for _ in 0..2 {
        assert_eq!(
            remove_theme(&root.0, &mut prefs, "warm").unwrap_err().code,
            "theme_duplicate_id"
        );
        assert_eq!(
            import_and_select(&root.0, &mut prefs, &pack("warm", "New"))
                .unwrap_err()
                .code,
            "theme_duplicate_id"
        );
        assert_eq!(
            validate_palette(&root.0, "custom:warm").unwrap_err().code,
            "theme_duplicate_id"
        );
    }
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "custom:warm");
    for (filename, name) in [("first.json", "First"), ("second.json", "Second")] {
        assert_eq!(
            fs::read_to_string(themes_dir(&root.0).join(filename)).unwrap(),
            pack("warm", name)
        );
    }
    assert!(import_and_select(&root.0, &mut prefs, &pack("other", "Independent")).is_ok());
}

#[test]
fn incomplete_local_catalog_preserves_preferences_and_never_imports_a_second_copy() {
    let root = Sandbox::new("incomplete");
    root.theme("first.json", "warm", "First");
    let mut prefs = TrayPrefs {
        theme_palette: "custom:warm".into(),
        ..TrayPrefs::default()
    };
    save_prefs(&root.0, &prefs).unwrap();
    let folder = themes_dir(&root.0);
    let inaccessible = root.0.join("saved-folder");
    fs::rename(&folder, &inaccessible).unwrap();
    fs::write(&folder, "not a directory").unwrap();
    assert_eq!(
        remove_theme(&root.0, &mut prefs, "warm").unwrap_err().code,
        "theme_catalog_unreadable"
    );
    assert_eq!(
        validate_palette(&root.0, "custom:warm").unwrap_err().code,
        "theme_catalog_unreadable"
    );
    fs::remove_file(&folder).unwrap();
    fs::rename(&inaccessible, &folder).unwrap();
    fs::write(folder.join("unknown.json"), b"{").unwrap();
    assert_eq!(
        remove_theme(&root.0, &mut prefs, "warm").unwrap_err().code,
        "theme_catalog_unreadable"
    );
    assert_eq!(
        import_and_select(&root.0, &mut prefs, &pack("new", "New"))
            .unwrap_err()
            .code,
        "theme_catalog_unreadable"
    );
    assert!(!folder.join("new.json").exists());
    assert!(folder.join("first.json").is_file());
    assert_eq!(load_prefs(&root.0), prefs);
    assert_eq!(prefs.theme_palette, "custom:warm");
    fs::remove_file(folder.join("unknown.json")).unwrap();
    remove_theme(&root.0, &mut prefs, "warm").unwrap();
    assert_eq!(load_prefs(&root.0).theme_palette, "default");
}

#[test]
fn a_readonly_package_with_the_same_id_is_shadowed_only_while_the_local_file_exists() {
    let local = Sandbox::new("override-local");
    let shared = Sandbox::new("override-shared");
    local.theme("first.json", "warm", "Local");
    shared.theme("another.json", "warm", "Shared");
    let extra = themes_dir(&shared.0);
    let resolve = || {
        resolve_theme(&themes_dir(&local.0), Some(&extra), "warm")
            .unwrap()
            .unwrap()
            .pack
    };
    assert_eq!(resolve().name, "Local");
    assert!(!resolve().readonly);
    remove_theme(&local.0, &mut TrayPrefs::default(), "warm").unwrap();
    assert_eq!(resolve().name, "Shared");
    assert!(resolve().readonly);
    assert!(extra.join("another.json").is_file());
}
