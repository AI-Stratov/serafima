use std::path::Path;
use std::process::Command;

fn main() {
    tauri_build::build();
    remote_staging();
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        widget_bridge();
    }
}

fn widget_bridge() {
    let bridge = "src/ui/tray/native_widget/WidgetFeedBridge.swift";
    let contract = "native-widget/shared/WidgetContract.swift";
    for source in [bridge, contract] {
        println!("cargo:rerun-if-changed={source}");
    }
    for name in ["DEVELOPER_DIR", "MACOSX_DEPLOYMENT_TARGET", "SDKROOT"] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    let arch = match std::env::var("CARGO_CFG_TARGET_ARCH").as_deref() {
        Ok("aarch64") => "arm64",
        Ok("x86_64") => "x86_64",
        other => panic!("unsupported widget host architecture: {other:?}"),
    };
    let minimum = std::env::var("MACOSX_DEPLOYMENT_TARGET").unwrap_or_else(|_| "13.0".into());
    let target = format!("{arch}-apple-macosx{minimum}");
    let out = std::path::PathBuf::from(std::env::var_os("OUT_DIR").expect("OUT_DIR"));
    let tool = Command::new("xcrun")
        .args(["--sdk", "macosx", "--find", "swiftc"])
        .output()
        .expect("xcrun --find swiftc");
    assert!(tool.status.success(), "macOS Swift compiler unavailable");
    let tool = String::from_utf8(tool.stdout).expect("swiftc path");
    let swiftc = Path::new(tool.trim());
    let libraries = swiftc
        .parent()
        .and_then(Path::parent)
        .expect("Swift toolchain")
        .join("lib/swift/macosx");
    let status = Command::new("xcrun")
        .args([
            "--sdk",
            "macosx",
            "swiftc",
            "-target",
            &target,
            "-parse-as-library",
            "-O",
            "-emit-library",
            "-static",
            "-module-name",
            "WidgetFeedBridge",
            bridge,
            contract,
            "-o",
        ])
        .arg(out.join("libWidgetFeedBridge.a"))
        .status()
        .expect("compile WidgetFeedBridge");
    assert!(status.success(), "could not build WidgetFeedBridge");
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-search=native={}", libraries.display());
    println!("cargo:rustc-link-lib=static=WidgetFeedBridge");
    println!("cargo:rustc-link-arg=-Wl,-rpath,/usr/lib/swift");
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
