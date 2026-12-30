//! Discovery and mutation of installed tray theme files.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};

use super::{CustomThemePack, MAX_THEME_FILE_BYTES, extra_themes_dir, normalize_and_validate_pack, themes_dir};
use crate::client_state::atomic_write;
use crate::ui::UiError;
use crate::ui::tray::prefs::{TrayPrefs, is_valid_theme_id, save_prefs};

pub(super) struct InstalledTheme {
    path: PathBuf,
    pub(super) pack: CustomThemePack,
}

#[derive(Default)]
struct ThemeDirectory {
    entries: BTreeMap<String, InstalledTheme>,
    duplicate_ids: BTreeSet<String>,
    incomplete: bool,
}

fn catalog_error() -> UiError {
    UiError::new(
        "theme_catalog_unreadable",
        "Не удалось проверить все файлы тем. Проверьте доступ к папке и содержимое JSON-файлов.",
    )
}

fn read_pack(path: &Path, readonly: bool) -> Result<Option<CustomThemePack>, UiError> {
    let meta = fs::metadata(path).map_err(|_| catalog_error())?;
    if !meta.is_file() {
        return Ok(None);
    }
    if meta.len() > MAX_THEME_FILE_BYTES as u64 {
        return Err(catalog_error());
    }
    let mut raw = Vec::new();
    fs::File::open(path)
        .and_then(|file| file.take(MAX_THEME_FILE_BYTES as u64 + 1).read_to_end(&mut raw))
        .map_err(|_| catalog_error())?;
    if raw.len() > MAX_THEME_FILE_BYTES {
        return Err(catalog_error());
    }
    let parsed = serde_json::from_slice(&raw).map_err(|_| catalog_error())?;
    normalize_and_validate_pack(parsed, readonly).map(Some)
}

impl ThemeDirectory {
    fn read(dir: &Path, readonly: bool) -> Self {
        let mut catalog = Self::default();
        let listing = match fs::read_dir(dir) {
            Ok(entries) => entries,
            Err(error) => {
                catalog.incomplete = error.kind() != ErrorKind::NotFound;
                return catalog;
            }
        };
        let mut paths = Vec::new();
        for entry in listing {
            match entry {
                Ok(entry) if entry.path().extension().is_some_and(|ext| ext == "json") => paths.push(entry.path()),
                Ok(_) => {}
                Err(_) => catalog.incomplete = true,
            }
        }
        paths.sort();
        for path in paths {
            match read_pack(&path, readonly) {
                Ok(Some(pack)) => {
                    if catalog.entries.contains_key(&pack.id) && !readonly {
                        catalog.duplicate_ids.insert(pack.id.clone());
                    }
                    catalog
                        .entries
                        .entry(pack.id.clone())
                        .or_insert(InstalledTheme { path, pack });
                }
                Ok(None) => {}
                Err(_) => catalog.incomplete = true,
            }
        }
        catalog
    }

    fn resolve(mut self, id: &str) -> Result<Option<InstalledTheme>, UiError> {
        if self.duplicate_ids.contains(id) {
            return Err(UiError::new(
                "theme_duplicate_id",
                "У нескольких файлов тем один идентификатор. Оставьте один файл с этим ID.",
            ));
        }
        if self.incomplete {
            return Err(catalog_error());
        }
        Ok(self.entries.remove(id))
    }
}

pub(super) fn installed_themes(data_dir: &Path) -> BTreeMap<String, InstalledTheme> {
    let local = themes_dir(data_dir);
    let mut themes = ThemeDirectory::read(&local, false).entries;
    if let Some(extra) = extra_themes_dir().filter(|path| *path != local) {
        for (id, theme) in ThemeDirectory::read(&extra, true).entries {
            themes.entry(id).or_insert(theme);
        }
    }
    themes
}

fn resolve_theme(local: &Path, extra: Option<&Path>, id: &str) -> Result<Option<InstalledTheme>, UiError> {
    let entry = ThemeDirectory::read(local, false).resolve(id)?;
    if entry.is_some() {
        return Ok(entry);
    }
    match extra.filter(|path| *path != local) {
        Some(path) => ThemeDirectory::read(path, true).resolve(id),
        None => Ok(None),
    }
}

pub(super) fn registered_theme(data_dir: &Path, id: &str) -> Result<Option<InstalledTheme>, UiError> {
    resolve_theme(&themes_dir(data_dir), extra_themes_dir().as_deref(), id)
}

fn reserve_theme_path(dir: &Path, id: &str) -> Result<PathBuf, UiError> {
    fs::create_dir_all(dir).map_err(|_| UiError::new("themes_io", "Не удалось создать папку тем"))?;
    let mut suffix = 0;
    loop {
        let name = if suffix == 0 {
            format!("{id}.json")
        } else {
            format!("{id}-{suffix}.json")
        };
        let path = dir.join(name);
        match fs::File::create_new(&path) {
            Ok(_) => return Ok(path),
            Err(error) if error.kind() == ErrorKind::AlreadyExists => suffix += 1,
            Err(_) => return Err(UiError::new("themes_io", "Не удалось создать файл темы")),
        }
    }
}

fn set_palette(data_dir: &Path, prefs: &mut TrayPrefs, palette: &str) -> Result<(), UiError> {
    if prefs.theme_palette != palette {
        let mut next = prefs.clone();
        next.theme_palette = palette.to_string();
        save_prefs(data_dir, &next)?;
        *prefs = next;
    }
    Ok(())
}

fn write_pack(path: &Path, raw: &str) -> Result<(), UiError> {
    atomic_write(path, raw.as_bytes()).map_err(|_| UiError::new("themes_io", "Не удалось записать файл темы"))
}

pub(super) fn import_and_select(data_dir: &Path, prefs: &mut TrayPrefs, raw: &str) -> Result<CustomThemePack, UiError> {
    if raw.len() > MAX_THEME_FILE_BYTES {
        return Err(UiError::new("theme_too_large", "Файл темы слишком большой"));
    }
    let parsed = serde_json::from_str(raw)
        .map_err(|_| UiError::new("invalid_theme_json", "Не удалось разобрать JSON-файл темы"))?;
    let pack = normalize_and_validate_pack(parsed, false)?;
    let palette = format!("custom:{}", pack.id);
    let existing = ThemeDirectory::read(&themes_dir(data_dir), false).resolve(&pack.id)?;
    if let Some(entry) = existing {
        let previous = prefs.theme_palette.clone();
        set_palette(data_dir, prefs, &palette)?;
        if let Err(error) = write_pack(&entry.path, raw) {
            set_palette(data_dir, prefs, &previous)?;
            return Err(error);
        }
    } else {
        let path = reserve_theme_path(&themes_dir(data_dir), &pack.id)?;
        if let Err(error) = write_pack(&path, raw).and_then(|_| set_palette(data_dir, prefs, &palette)) {
            remove_file(&path)?;
            return Err(error);
        }
    }
    Ok(pack)
}

fn remove_file(path: &Path) -> Result<(), UiError> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == ErrorKind::NotFound => Ok(()),
        Err(_) => Err(UiError::new("themes_io", "Не удалось удалить файл темы")),
    }
}

pub(super) fn remove_theme(data_dir: &Path, prefs: &mut TrayPrefs, id: &str) -> Result<(), UiError> {
    if !is_valid_theme_id(id) {
        return Err(UiError::new("invalid_theme_id", "Некорректный идентификатор темы"));
    }
    let entry = registered_theme(data_dir, id)?;
    if entry.as_ref().is_some_and(|theme| theme.pack.readonly) {
        return Err(UiError::new("theme_readonly", "Эта тема доступна только для чтения"));
    }
    let palette = format!("custom:{id}");
    let active = prefs.theme_palette == palette;
    if active {
        set_palette(data_dir, prefs, "default")?;
    }
    if let Some(theme) = entry
        && let Err(error) = remove_file(&theme.path)
    {
        if active {
            set_palette(data_dir, prefs, &palette)?;
        }
        return Err(error);
    }
    Ok(())
}

#[cfg(test)]
mod tests;
