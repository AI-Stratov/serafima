use std::path::PathBuf;

use serafima_text_driver_harness::probe::{self, CliArgs, Flow, SCENARIOS};
use serafima_text_driver_harness::test_support::init_crypto;

fn fail_usage(msg: &str) -> ! {
    eprintln!("text_native_probe: {msg}");
    eprintln!(
        "usage: text_native_probe --config PATH --state-dir PATH --evidence-dir PATH --scenario <{}> [--phase cut]",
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

fn parse_args() -> CliArgs {
    let mut it = std::env::args().skip(1);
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
    CliArgs {
        config: PathBuf::from(config.unwrap_or_else(|| fail_usage("missing --config"))),
        state_dir: PathBuf::from(state_dir.unwrap_or_else(|| fail_usage("missing --state-dir"))),
        evidence_dir: PathBuf::from(evidence_dir.unwrap_or_else(|| fail_usage("missing --evidence-dir"))),
        scenario: scenario.unwrap_or_else(|| fail_usage("missing --scenario")),
        phase,
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    init_crypto();
    let args = parse_args();
    if !SCENARIOS.contains(&args.scenario.as_str()) {
        fail_usage(&format!("unknown scenario: {}", args.scenario));
    }
    match probe::run_cli(&args).await {
        Ok(Flow::Cut) => std::process::exit(0),
        Ok(Flow::Done) => {}
        Err(e) => {
            eprintln!("text_native_probe: {e}");
            std::process::exit(1);
        }
    }
}
