use std::path::Path;

fn main() {
    tauri_build::build();
    remote_staging();
}

fn remote_staging() {
    println!("cargo:rerun-if-env-changed=SERAFIMA_REMOTE_STAGING");
    let out_dir = Path::new(&std::env::var("OUT_DIR").expect("OUT_DIR")).to_path_buf();
    let code = match std::env::var("SERAFIMA_REMOTE_STAGING") {
        Ok(dir) => {
            for name in ["identity.json", "client_profile.json", "draft-policy.json", "connection-policy.json"] {
                let src = Path::new(&dir).join(name);
                println!("cargo:rerun-if-changed={}", src.display());
                let bytes =
                    std::fs::read(&src).unwrap_or_else(|e| panic!("SERAFIMA_REMOTE_STAGING: {}: {e}", src.display()));
                std::fs::write(out_dir.join(name), &bytes).expect("копия staging в OUT_DIR");
            }
            "pub const IDENTITY_JSON: Option<&str> = Some(include_str!(concat!(env!(\"OUT_DIR\"), \"/identity.json\")));\npub const CLIENT_PROFILE_JSON: Option<&str> = Some(include_str!(concat!(env!(\"OUT_DIR\"), \"/client_profile.json\")));\npub const DRAFT_POLICY_JSON: Option<&str> = Some(include_str!(concat!(env!(\"OUT_DIR\"), \"/draft-policy.json\")));\npub const CONNECTION_POLICY_JSON: Option<&str> = Some(include_str!(concat!(env!(\"OUT_DIR\"), \"/connection-policy.json\")));\n".to_string()
        }
        Err(_) => {
            "pub const IDENTITY_JSON: Option<&str> = None;\npub const CLIENT_PROFILE_JSON: Option<&str> = None;\npub const DRAFT_POLICY_JSON: Option<&str> = None;\npub const CONNECTION_POLICY_JSON: Option<&str> = None;\n"
                .to_string()
        }
    };
    std::fs::write(out_dir.join("remote_staging.rs"), code).expect("remote_staging.rs");
}
