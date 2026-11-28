use serafima_desktop::distribution::{self, config};
use serafima_desktop::ui;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut mode = Mode::Normal;
    let mut config_arg: Option<String> = None;
    let mut rest = args.as_slice();
    loop {
        match rest {
            [flag, tail @ ..] if flag == "--check-product" => {
                mode = Mode::CheckProduct;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--probe-ui" => {
                mode = Mode::Probe;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--connection-status" => {
                mode = Mode::ConnectionStatus;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--configure-connection" => {
                mode = Mode::ConfigureConnection;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--support-report" => {
                mode = Mode::SupportReport;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--probe-startup" => {
                mode = Mode::ProbeStartup;
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--draft-recovery-list" => {
                mode = Mode::DraftRecovery(distribution::draft_recovery::Action::List);
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--draft-recovery-show" => {
                mode = Mode::DraftRecovery(distribution::draft_recovery::Action::Show);
                rest = tail;
            }
            [flag, tail @ ..] if flag == "--draft-recovery-apply" => {
                mode = Mode::DraftRecovery(distribution::draft_recovery::Action::Apply);
                rest = tail;
            }
            [flag, path, tail @ ..] if flag == "--remote-config" => {
                config_arg = Some(path.clone());
                rest = tail;
            }
            [] => break,
            [unknown, ..] => {
                eprintln!("неизвестный аргумент {unknown}");
                std::process::exit(2);
            }
        }
    }
    match mode {
        Mode::CheckProduct => {
            let code = distribution::check_product();
            std::process::exit(code);
        }
        Mode::Probe => {
            let code = probe(config_arg.as_deref());
            std::process::exit(code);
        }
        Mode::Normal => {
            let code = run(config_arg.as_deref());
            if code != 0 {
                std::process::exit(code);
            }
        }
        Mode::ProbeStartup => {
            std::process::exit(probe_startup(config_arg.as_deref()));
        }
        Mode::SupportReport => println!("{}", distribution::support_report(config_arg.as_deref())),
        Mode::DraftRecovery(action) => {
            use std::io::Read;
            let result = (|| {
                let mut input = Vec::new();
                if !matches!(action, distribution::draft_recovery::Action::List) {
                    std::io::stdin()
                        .take(1_048_577)
                        .read_to_end(&mut input)
                        .map_err(|_| "Не удалось прочитать решение о восстановлении")?;
                    if input.len() > 1_048_576 {
                        return Err("Решение о восстановлении слишком большое".into());
                    }
                }
                distribution::draft_recovery::run(config_arg.as_deref(), action, &input)
            })();
            match result {
                Ok(value) => println!("{}", serde_json::json!({"ok":true,"result":value})),
                Err(error) => {
                    println!("{}", serde_json::json!({"ok":false,"error":error}));
                    std::process::exit(2);
                }
            }
        }
        Mode::ConnectionStatus => match distribution::bootstrap(config_arg.as_deref()) {
            Ok(setup) => println!("{}", setup.status()),
            Err(_) => {
                println!("{}", serde_json::json!({"state":"blocked","issue":"setup_unavailable"}));
                std::process::exit(2);
            }
        },
        Mode::ConfigureConnection => {
            use std::io::Read;
            let result = tauri::async_runtime::block_on(async {
                let setup = distribution::bootstrap(config_arg.as_deref())
                    .map_err(|_| ui::UiError::new("storage_unavailable", "Настройка подключения недоступна"))?;
                let mut raw = String::new();
                std::io::stdin()
                    .take(1_048_577)
                    .read_to_string(&mut raw)
                    .map_err(|_| ui::UiError::new("bad_request", "Проверь данные подключения"))?;
                if raw.len() > 1_048_576 {
                    return Err(ui::UiError::new("bad_request", "Проверь данные подключения"));
                }
                let input = serde_json::from_str::<distribution::onboarding::ConfigureInput>(&raw)
                    .map_err(|_| ui::UiError::new("bad_request", "Проверь данные подключения"))?;
                setup.configure(input).await
            });
            match result {
                Ok(value) => println!("{}", serde_json::json!({"ok":true,"result":value})),
                Err(error) => {
                    println!("{}", serde_json::json!({"ok":false,"error":error}));
                    std::process::exit(2);
                }
            }
        }
    }
}

enum Mode {
    CheckProduct,
    Probe,
    Normal,
    ConnectionStatus,
    ConfigureConnection,
    SupportReport,
    ProbeStartup,
    DraftRecovery(distribution::draft_recovery::Action),
}

fn setup(config_arg: Option<&str>) -> Result<config::RemoteSetup, String> {
    config::startup(config_arg)
}

fn probe(config_arg: Option<&str>) -> i32 {
    tauri::async_runtime::block_on(async {
        let setup = match setup(config_arg) {
            Ok(setup) => setup,
            Err(reason) => {
                eprintln!("{reason}");
                return 2;
            }
        };
        let identity = setup.identity.clone();
        let profile = match distribution::embedded_client_profile() {
            Some(profile) => profile,
            None => {
                eprintln!("сборка без embedded client profile");
                return 2;
            }
        };
        let controller = match setup.controller(profile) {
            Ok(controller) => std::sync::Arc::new(controller),
            Err(reason) => {
                eprintln!("{reason}");
                return 2;
            }
        };
        distribution::probe::serve(controller, identity).await
    })
}

enum PreparedLaunch {
    Chat {
        controller: Box<ui::controller::Controller>,
        identity: distribution::Identity,
        bootstrap: Option<distribution::onboarding::Bootstrap>,
    },
    Setup {
        bootstrap: distribution::onboarding::Bootstrap,
        identity: distribution::Identity,
    },
}

fn prepare_normal(config_arg: Option<&str>) -> Result<PreparedLaunch, String> {
    let setup = match setup(config_arg) {
        Ok(setup) => setup,
        Err(reason) => return prepare_setup(config_arg, &reason),
    };
    let identity = setup.identity.clone();
    let profile = distribution::embedded_client_profile().ok_or("Нет профиля приложения")?;
    let controller = match setup.controller(profile) {
        Ok(controller) => controller,
        Err(reason) => {
            drop(setup);
            return prepare_setup(config_arg, &reason);
        }
    };
    let bootstrap = distribution::bootstrap(config_arg).ok();
    Ok(PreparedLaunch::Chat {
        controller: Box::new(controller),
        identity,
        bootstrap,
    })
}

fn prepare_setup(config_arg: Option<&str>, reason: &str) -> Result<PreparedLaunch, String> {
    let setup = distribution::bootstrap(config_arg)?;
    let setup = if setup.status()["state"] == "ready" {
        setup.blocked(if reason.contains("занят") {
            "state_busy"
        } else {
            "state_invalid"
        })
    } else {
        setup
    };
    let setup = if ui::config::text_mode_selected() {
        setup.blocked("setup_unavailable")
    } else {
        setup
    };
    Ok(PreparedLaunch::Setup {
        bootstrap: setup,
        identity: distribution::identity()?,
    })
}

fn run(config_arg: Option<&str>) -> i32 {
    let result = match prepare_normal(config_arg) {
        Ok(prepared) => {
            let context = tauri::generate_context![];
            match prepared {
                PreparedLaunch::Chat {
                    controller,
                    identity,
                    bootstrap,
                } => ui::run_with_bootstrap(*controller, Some(identity), context, bootstrap),
                PreparedLaunch::Setup { bootstrap, identity } => ui::run_setup(bootstrap, identity, context),
            }
        }
        Err(_) => Err("Не удалось проверить состав приложения".to_string()),
    };
    match result {
        Ok(()) => 0,
        Err(_) => {
            eprintln!("Не удалось открыть Серафиму");
            2
        }
    }
}

fn probe_startup(config_arg: Option<&str>) -> i32 {
    match prepare_normal(config_arg) {
        Ok(PreparedLaunch::Chat { .. }) => {
            println!(
                "{}",
                serde_json::json!({"window":"chat","connection":{"state":"ready","issue":null}})
            );
            0
        }
        Ok(PreparedLaunch::Setup { bootstrap, .. }) => {
            println!(
                "{}",
                serde_json::json!({"window":"setup","connection":bootstrap.status()})
            );
            0
        }
        Err(_) => {
            println!(
                "{}",
                serde_json::json!({"window":null,"connection":{"state":"blocked","issue":"setup_unavailable"}})
            );
            2
        }
    }
}
