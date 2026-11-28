use std::path::{Path, PathBuf};

const MANIFEST_FILE: &str = "product-manifest.json";

pub fn resources_root() -> Result<ResourceRoot, String> {
    let exe = std::env::current_exe().map_err(|e| format!("current_exe: {e}"))?;
    let root = exe
        .parent()
        .ok_or("current_exe без каталога")?
        .parent()
        .ok_or("current_exe без .app каталога")?
        .join("Resources");
    ResourceRoot::open(&root).map_err(|e| format!("resources root: {e:?}"))
}

pub struct ResourceRoot {
    resolved: PathBuf,
}

#[derive(Debug)]
pub enum PathError {
    Missing(String),
    Outside(String),
    Io(String),
}

impl PathError {
    pub fn failure_id(&self) -> String {
        match self {
            PathError::Missing(_) => "file_missing".to_string(),
            PathError::Outside(_) => "resource_escape".to_string(),
            PathError::Io(_) => "file_io".to_string(),
        }
    }
}

impl ResourceRoot {
    pub fn open(root: &Path) -> Result<ResourceRoot, PathError> {
        let resolved =
            std::fs::canonicalize(root).map_err(|e| PathError::Missing(format!("{}: {e}", root.display())))?;
        Ok(ResourceRoot { resolved })
    }

    pub fn resolve(&self, rel: &str) -> Result<PathBuf, PathError> {
        let candidate = self.resolved.join(rel);
        let resolved = std::fs::canonicalize(&candidate).map_err(|e| {
            if e.kind() == std::io::ErrorKind::NotFound {
                PathError::Missing(rel.to_string())
            } else {
                PathError::Io(format!("{rel}: {e}"))
            }
        })?;
        if !resolved.starts_with(&self.resolved) {
            return Err(PathError::Outside(rel.to_string()));
        }
        Ok(resolved)
    }

    pub fn read(&self, rel: &str) -> Result<Vec<u8>, PathError> {
        let path = self.resolve(rel)?;
        std::fs::read(&path).map_err(|e| {
            if e.kind() == std::io::ErrorKind::NotFound {
                PathError::Missing(rel.to_string())
            } else {
                PathError::Io(format!("{rel}: {e}"))
            }
        })
    }

    pub fn manifest_path(&self) -> PathBuf {
        self.resolved.join(MANIFEST_FILE)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TempDir(PathBuf);

    impl TempDir {
        fn new(name: &str) -> TempDir {
            let dir = std::env::temp_dir().join(format!(
                "distribution-paths-{name}-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .expect("clock")
                    .as_nanos()
            ));
            std::fs::create_dir_all(&dir).expect("mkdir");
            TempDir(dir)
        }
    }

    impl Drop for TempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn internal_symlink_allowed() {
        let tmp = TempDir::new("internal");
        std::fs::write(tmp.0.join("real.json"), b"{}").expect("write");
        std::os::unix::fs::symlink("real.json", tmp.0.join("link.json")).expect("symlink");
        let root = ResourceRoot::open(&tmp.0).expect("root");
        assert_eq!(root.read("link.json").expect("read"), b"{}");
    }

    #[test]
    fn escaping_symlink_rejected() {
        let outside = TempDir::new("outside");
        std::fs::write(outside.0.join("secret"), b"x").expect("write");
        let tmp = TempDir::new("escape");
        std::os::unix::fs::symlink(outside.0.join("secret"), tmp.0.join("payload")).expect("symlink");
        let root = ResourceRoot::open(&tmp.0).expect("root");
        let error = root.read("payload").expect_err("escape");
        assert!(matches!(error, PathError::Outside(_)));
    }

    #[test]
    fn missing_file_reports_missing() {
        let tmp = TempDir::new("missing");
        let root = ResourceRoot::open(&tmp.0).expect("root");
        let error = root.read("nope.json").expect_err("missing");
        assert!(matches!(error, PathError::Missing(_)));
        assert_eq!(error.failure_id(), "file_missing");
    }

    #[test]
    fn relocated_root_accepted() {
        let tmp = TempDir::new("relocated");
        std::fs::write(tmp.0.join(MANIFEST_FILE), b"{}").expect("write");
        let root = ResourceRoot::open(&tmp.0).expect("root");
        assert!(root.manifest_path().exists());
    }
}
