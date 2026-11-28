use std::io::Write;

use serafima_text_driver_harness::probe::{CliArgs, Flow, SCENARIOS};
use serafima_text_driver_harness::test_support::init_crypto;
use serafima_ui_driver_harness::probe::{Probe, parse_request, response};
use serafima_ui_driver_harness::ui::config::UiConfig;

fn log(message: &str) {
    eprintln!("[ui-bridge-probe] {message}");
}

fn fail_usage(msg: &str) -> ! {
    eprintln!("ui_bridge_probe: {msg}");
    eprintln!(
        "usage: ui_bridge_probe CONFIG_PATH | ui_bridge_probe --config PATH --state-dir PATH --evidence-dir PATH --scenario <{}> [--phase cut]",
        SCENARIOS.join("|")
    );
    std::process::exit(2);
}

fn take_value(it: &mut impl Iterator<Item = String>, flag: &str) -> String {
    match it.next() {
        Some(v) if !v.is_empty() => v,
        _ => fail_usage(&format!("missing value for {flag}")),
    }
}

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    if argv.first().map(|arg| arg.starts_with("--")).unwrap_or(false) {
        run_flag_mode(argv);
        return;
    }
    let config_path = argv
        .first()
        .cloned()
        .or_else(|| std::env::var("SERAFIMA_UI_CONFIG").ok())
        .unwrap_or_else(|| {
            log("нет SERAFIMA_UI_CONFIG и аргумента с путём конфига");
            std::process::exit(2);
        });
    let rt = tokio::runtime::Builder::new_multi_thread()
        .enable_all()
        .build()
        .expect("runtime");
    rt.block_on(bridge_main(config_path, argv.get(1).cloned()));
}

fn run_flag_mode(argv: Vec<String>) {
    init_crypto();
    let mut it = argv.into_iter();
    let (mut config, mut state_dir, mut evidence_dir, mut scenario, mut phase) = (None, None, None, None, None);
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--config" => config = Some(take_value(&mut it, "--config")),
            "--state-dir" => state_dir = Some(take_value(&mut it, "--state-dir")),
            "--evidence-dir" => evidence_dir = Some(take_value(&mut it, "--evidence-dir")),
            "--scenario" => scenario = Some(take_value(&mut it, "--scenario")),
            "--phase" => phase = Some(take_value(&mut it, "--phase")),
            _ => fail_usage(&format!("unknown argument: {arg}")),
        }
    }
    let args = CliArgs {
        config: std::path::PathBuf::from(config.unwrap_or_else(|| fail_usage("missing --config"))),
        state_dir: std::path::PathBuf::from(state_dir.unwrap_or_else(|| fail_usage("missing --state-dir"))),
        evidence_dir: std::path::PathBuf::from(evidence_dir.unwrap_or_else(|| fail_usage("missing --evidence-dir"))),
        scenario: scenario.unwrap_or_else(|| fail_usage("missing --scenario")),
        phase,
    };
    if !SCENARIOS.contains(&args.scenario.as_str()) {
        fail_usage(&format!("unknown scenario: {}", args.scenario));
    }
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("runtime");
    match rt.block_on(serafima_text_driver_harness::probe::run_cli(&args)) {
        Ok(Flow::Cut) => std::process::exit(0),
        Ok(Flow::Done) => {}
        Err(e) => {
            eprintln!("ui_bridge_probe: {e}");
            std::process::exit(1);
        }
    }
}

async fn bridge_main(config_path: String, profile_path: Option<String>) {
    let loaded = if profile_path.is_some() {
        UiConfig::load_for_product(std::path::Path::new(&config_path), "assistant")
    } else {
        UiConfig::load(std::path::Path::new(&config_path))
    };
    let config = match loaded {
        Ok(config) => config,
        Err(e) => {
            log(&format!("config: {e}"));
            std::process::exit(2);
        }
    };
    log("started");
    let started = match profile_path {
        Some(path) => std::fs::read_to_string(path)
            .and_then(|profile| Probe::new_with_profile(config, &profile).map_err(std::io::Error::other))
            .map_err(|error| error.to_string()),
        None => Probe::new(config),
    };
    let mut probe = match started {
        Ok(probe) => probe,
        Err(e) => {
            log(&format!("controller: {e}"));
            std::process::exit(2);
        }
    };
    let mut stdin = tokio::io::BufReader::new(tokio::io::stdin());
    let mut stdout = std::io::BufWriter::new(std::io::stdout());
    let mut line = String::new();
    loop {
        line.clear();
        match tokio::io::AsyncBufReadExt::read_line(&mut stdin, &mut line).await {
            Ok(0) => break,
            Ok(_) => {}
            Err(e) => {
                log(&format!("stdin: {e}"));
                break;
            }
        }
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        match parse_request(trimmed) {
            Ok((id, method, input)) => {
                log(&format!("request {id} {method}"));
                let result = probe.dispatch(&method, &input).await;
                write_line(&mut stdout, &response(&id, result));
            }
            Err(e) => {
                log(&format!("rejected: {}", e.message));
            }
        }
        for event in probe.drain_events() {
            write_line(&mut stdout, &event);
        }
    }
    log("stdin closed");
}

fn write_line(stdout: &mut std::io::BufWriter<std::io::Stdout>, value: &serde_json::Value) {
    serde_json::to_writer(&mut *stdout, value).expect("serialize");
    stdout.write_all(b"\n").expect("newline");
    stdout.flush().expect("flush");
}
