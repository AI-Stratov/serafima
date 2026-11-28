use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::Arc;

pub const LOCK_FILE: &str = "text-client.lock";
const MODE: u32 = 0o600;

pub(crate) struct StateImage {
    pub bytes: Vec<u8>,
    pub mode: u32,
}

pub(crate) fn read_state_file(path: &Path, limit: u64) -> Result<Option<StateImage>, String> {
    let metadata = match std::fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err("Не удалось проверить сохранённое состояние".into()),
    };
    if !metadata.is_file()
        || metadata.file_type().is_symlink()
        || metadata.uid() != unsafe { libc::geteuid() }
        || metadata.len() > limit
    {
        return Err("Сохранённое состояние недоступно для безопасного чтения".into());
    }
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| "Не удалось прочитать сохранённое состояние")?;
    let opened = file
        .metadata()
        .map_err(|_| "Не удалось проверить сохранённое состояние")?;
    if opened.dev() != metadata.dev() || opened.ino() != metadata.ino() {
        return Err("Сохранённое состояние изменилось во время чтения".into());
    }
    let mut bytes = Vec::new();
    file.take(limit + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| "Не удалось прочитать сохранённое состояние")?;
    if bytes.len() as u64 > limit {
        return Err("Сохранённое состояние слишком большое".into());
    }
    Ok(Some(StateImage {
        bytes,
        mode: metadata.mode() & 0o7777,
    }))
}

pub(crate) fn validate_atomic_temporary(path: &Path) -> Result<(), String> {
    let name = path.file_name().ok_or("Нет имени файла состояния")?;
    let temporary = path.with_file_name(format!(".{}_tmp", name.to_string_lossy()));
    match std::fs::symlink_metadata(temporary) {
        Ok(metadata)
            if !metadata.is_file()
                || metadata.file_type().is_symlink()
                || metadata.nlink() != 1
                || metadata.uid() != unsafe { libc::geteuid() } =>
        {
            Err("Временный файл состояния недоступен для безопасной записи".into())
        }
        Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
            Err("Не удалось проверить временный файл состояния".into())
        }
        _ => Ok(()),
    }
}

pub struct DirLock {
    _file: File,
    path: PathBuf,
}

impl DirLock {
    pub fn acquire(data_dir: &Path) -> Result<DirLock, String> {
        match std::fs::symlink_metadata(data_dir) {
            Ok(metadata)
                if !metadata.is_dir()
                    || metadata.file_type().is_symlink()
                    || metadata.uid() != unsafe { libc::geteuid() } =>
            {
                return Err("Каталог состояния недоступен для безопасного открытия".into());
            }
            Err(error) if error.kind() != std::io::ErrorKind::NotFound => {
                return Err("Не удалось проверить каталог состояния".into());
            }
            _ => {}
        }
        std::fs::create_dir_all(data_dir).map_err(|e| format!("data_dir: {e}"))?;
        let path = data_dir.join(LOCK_FILE);
        let before = match std::fs::symlink_metadata(&path) {
            Ok(metadata)
                if !metadata.is_file()
                    || metadata.file_type().is_symlink()
                    || metadata.nlink() != 1
                    || metadata.uid() != unsafe { libc::geteuid() } =>
            {
                return Err("Writer lease недоступен для безопасного открытия".into());
            }
            Ok(metadata) => Some(metadata),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => None,
            Err(_) => return Err("Не удалось проверить writer lease".into()),
        };
        let file = OpenOptions::new()
            .write(true)
            .create(true)
            .mode(MODE)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(&path)
            .map_err(|e| format!("{}: {e}", path.display()))?;

        let opened = file.metadata().map_err(|_| "Не удалось проверить writer lease")?;
        if !opened.is_file()
            || opened.uid() != unsafe { libc::geteuid() }
            || before.is_some_and(|before| before.dev() != opened.dev() || before.ino() != opened.ino())
        {
            return Err("Writer lease изменился во время открытия".into());
        }
        match file.try_lock() {
            Ok(()) => {
                file.set_permissions(std::fs::Permissions::from_mode(MODE))
                    .map_err(|_| "Не удалось защитить writer lease")?;
                Ok(DirLock { _file: file, path })
            }
            Err(std::fs::TryLockError::WouldBlock) => Err(format!("{} занят другим процессом writer", path.display())),
            Err(std::fs::TryLockError::Error(e)) => Err(format!("{}: {e}", path.display())),
        }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}

pub fn open_with_lease(data_dir: &Path) -> Result<(Arc<DirLock>, PathBuf), String> {
    let lock = DirLock::acquire(data_dir)?;
    let path = lock.path().to_path_buf();
    Ok((Arc::new(lock), path))
}

pub fn atomic_write(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    validate_atomic_temporary(path).map_err(std::io::Error::other)?;
    let dir = path
        .parent()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "путь без каталога"))?;
    let name = path
        .file_name()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "путь без имени"))?;
    let tmp = dir.join(format!(".{}_tmp", name.to_string_lossy()));
    {
        let mut file = OpenOptions::new()
            .write(true)
            .create(true)
            .truncate(true)
            .mode(MODE)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(&tmp)?;
        file.write_all(bytes)?;
        file.set_permissions(std::fs::Permissions::from_mode(MODE))?;
        file.sync_all()?;
    }
    std::fs::rename(&tmp, path)?;
    File::open(dir)?.sync_all()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn lease_refuses_symlink_lock_without_changing_target_mode_or_bytes() {
        let root = std::env::temp_dir().join(format!("r6-lease-file-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let target = root.join("foreign");
        std::fs::write(&target, b"protected").unwrap();
        std::fs::set_permissions(&target, std::fs::Permissions::from_mode(0o640)).unwrap();
        symlink(&target, root.join(LOCK_FILE)).unwrap();
        let refused = DirLock::acquire(&root).is_err();
        assert_eq!(std::fs::read(&target).unwrap(), b"protected");
        let mode = std::fs::metadata(&target).unwrap().permissions().mode() & 0o777;
        std::fs::remove_dir_all(&root).unwrap();
        assert!(refused);
        assert_eq!(mode, 0o640);
    }

    #[test]
    fn lease_refuses_symlink_directory_without_creating_a_foreign_lock() {
        let root = std::env::temp_dir().join(format!("r6-lease-directory-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let target = root.join("foreign");
        std::fs::create_dir(&target).unwrap();
        let link = root.join("state");
        symlink(&target, &link).unwrap();
        let refused = DirLock::acquire(&link).is_err();
        let changed = target.join(LOCK_FILE).exists();
        std::fs::remove_dir_all(&root).unwrap();
        assert!(refused);
        assert!(!changed);
    }
}
