use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{Duration, SystemTime};

use futures_util::{SinkExt, StreamExt};
use serde::Serialize;
use serde_json::{Value, json};
use tokio::sync::{Mutex, Notify, mpsc, oneshot};

use crate::settings::{self, Settings};
use tokio_tungstenite::tungstenite::Message;

const KEEP: usize = 300;

#[derive(Default)]
struct Cache {
    hello: Option<Value>,
    state: Option<Value>,
    face: Option<Value>,
    unread: Option<Value>,
    asks: Option<Value>,
    quick: Option<Value>,
    secret: Option<Value>,
    lines: Vec<Value>,
    deeds: Vec<Value>,
    down: Option<String>,
}

impl Cache {
    fn absorb(&mut self, ev: &Value) {
        let keep = |list: &mut Vec<Value>| {
            let extra = list.len().saturating_sub(KEEP);
            list.drain(..extra);
        };
        match ev["type"].as_str() {
            Some("hello") => {
                self.hello = Some(ev.clone());
                self.secret = None;
                self.down = None;
            }
            Some("persona") => {
                if let Some(hello) = &mut self.hello {
                    hello["persona"] = json!({"id": ev["id"], "name": ev["name"]});
                }
            }
            Some("state") => self.state = Some(ev.clone()),
            Some("face") => self.face = Some(ev.clone()),
            Some("unread") => self.unread = Some(ev.clone()),
            Some("asks") => self.asks = Some(ev.clone()),
            Some("quick") => self.quick = Some(ev.clone()),
            Some("secret") => self.secret = Some(ev.clone()),
            Some("history") => {
                self.lines = ev["lines"].as_array().cloned().unwrap_or_default();
                self.deeds = ev["deeds"].as_array().cloned().unwrap_or_default();
            }
            Some("said") => {
                self.lines.push(ev.clone());
                keep(&mut self.lines);
            }
            Some("did") => {
                self.deeds.push(ev.clone());
                keep(&mut self.deeds);
            }
            _ => {}
        }
    }

    fn snapshot(&self) -> Vec<Value> {
        let mut out: Vec<Value> = [&self.hello, &self.state, &self.face]
            .into_iter()
            .flatten()
            .cloned()
            .collect();
        if self.hello.is_some() {
            out.push(json!({"type": "history", "lines": self.lines, "deeds": self.deeds}));
        }
        out.extend(self.unread.clone());
        out.extend(self.asks.clone());
        out.extend(self.quick.clone());
        out.extend(self.secret.clone());
        out
    }
}

#[derive(Clone, Serialize)]
pub struct Numbered {
    pub seq: u64,
    pub ev: Value,
}

pub trait Windows: Send + Sync + 'static {
    fn server(&self, to: Option<&str>, ev: &Numbered);
    fn down(&self, why: &str);
    fn setup(&self, on: bool);
}

fn addressee(kind: Option<&str>) -> Option<&'static str> {
    match kind {
        Some("picture" | "sound" | "keys" | "transcript") => Some("panel"),
        Some("cabinet" | "memory" | "acted") => Some("cabinet"),
        _ => None,
    }
}

const REFUSABLE: [&str; 5] = ["chat", "image", "secret", "expect_secret", "memory"];

#[derive(Serialize)]
pub struct Snapshot {
    seq: u64,
    events: Vec<Value>,
    down: Option<String>,
    setup: bool,
}

#[derive(Default)]
pub struct Hub {
    cache: Mutex<Cache>,
    out: Mutex<Option<mpsc::UnboundedSender<Outgoing>>>,
    seq: AtomicU64,
    setup: AtomicBool,

    asker: Mutex<Option<String>>,

    pub relink: Notify,
}

impl Hub {
    pub async fn snapshot(&self) -> Snapshot {
        let cache = self.cache.lock().await;
        Snapshot {
            seq: self.seq.load(Ordering::SeqCst),
            events: cache.snapshot(),
            down: cache.down.clone(),
            setup: self.setup.load(Ordering::SeqCst),
        }
    }

    fn needs_setup(&self, out: &impl Windows, setup: bool) {
        if self.setup.swap(setup, Ordering::SeqCst) != setup {
            out.setup(setup);
        }
    }

    pub async fn send(&self, from: &str, msg: &Value) -> bool {
        let (done, sent) = oneshot::channel();
        let queued = match self.out.lock().await.as_ref() {
            Some(tx) => {
                if REFUSABLE.contains(&msg["type"].as_str().unwrap_or_default()) {
                    *self.asker.lock().await = Some(from.to_string());
                }
                tx.send((msg.to_string(), done)).is_ok()
            }
            None => false,
        };
        queued && matches!(tokio::time::timeout(SEND_WITHIN, sent).await, Ok(Ok(true)))
    }

    async fn forget(&self) {
        *self.cache.lock().await = Cache::default();
    }

    async fn deliver(&self, out: &impl Windows, ev: Value) {
        let mut cache = self.cache.lock().await;
        cache.absorb(&ev);
        let seq = self.seq.fetch_add(1, Ordering::SeqCst) + 1;
        let to = match ev["type"].as_str() {
            Some("refused") => self.asker.lock().await.clone(),
            kind => addressee(kind).map(str::to_string),
        };
        out.server(to.as_deref(), &Numbered { seq, ev });
    }

    async fn down(&self, out: &impl Windows, why: &str) {
        *self.out.lock().await = None;
        self.cache.lock().await.down = Some(why.to_string());
        out.down(why);
    }
}

type Outgoing = (String, oneshot::Sender<bool>);

struct Link {
    url: String,
    connector: Option<tokio_tungstenite::Connector>,
}

fn link(dir: &std::path::Path) -> Result<Link, String> {
    let s = Settings::load(dir);
    let Some(token) = settings::token(dir).filter(|_| !s.url.is_empty()) else {
        return Err("Связь не настроена: вставь ключ связи. На сервере: sudo serafima pair.".into());
    };
    s.check()?;
    let url = s.url.clone();
    let connector = match s.fingerprint.trim() {
        "" => None,
        print => {
            let config = serafima_protocol::pin::client_config(print).map_err(|e| format!("Отпечаток: {e}"))?;
            Some(tokio_tungstenite::Connector::Rustls(Arc::new(config)))
        }
    };
    let token: String = token
        .bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect();
    Ok(Link {
        url: format!("{url}?token={token}"),
        connector,
    })
}

fn unreachable(error: &str) -> String {
    if cfg!(target_os = "macos") && error.contains("os error 65") {
        return "Сервер недоступен. Если он включён, проверь, что «Серафима» включена в Системных настройках → Конфиденциальность и безопасность → Локальная сеть. Пробую снова…"
            .into();
    }
    format!("Не подключилась к серверу: {error}. Пробую снова…")
}

#[derive(Clone, Copy)]
struct Timing {
    connect_within: Duration,
    ping_every: Duration,

    silent_for: Duration,
    probe_within: Duration,
    first_retry: Duration,
    last_retry: Duration,
}

const TIMING: Timing = Timing {
    connect_within: Duration::from_secs(15),
    ping_every: Duration::from_secs(25),
    silent_for: Duration::from_secs(60),
    probe_within: Duration::from_secs(5),
    first_retry: Duration::from_secs(1),
    last_retry: Duration::from_secs(60),
};
const SEND_WITHIN: Duration = Duration::from_secs(15);

fn quiet(since: SystemTime) -> Duration {
    SystemTime::now().duration_since(since).unwrap_or_default()
}

async fn take(
    hub: &Arc<Hub>,
    out: &impl Windows,
    msg: Option<Result<Message, tokio_tungstenite::tungstenite::Error>>,
) -> bool {
    match msg {
        Some(Ok(Message::Text(raw))) => {
            match serde_json::from_str::<Value>(&raw) {
                Ok(ev) => hub.deliver(out, ev).await,
                Err(e) => eprintln!("непонятное событие сервера: {e}"),
            }
            true
        }
        Some(Ok(Message::Close(_))) | Some(Err(_)) | None => false,
        Some(Ok(_)) => true,
    }
}

pub async fn run(hub: Arc<Hub>, out: impl Windows, dir: PathBuf) {
    keep(hub, out, TIMING, || link(&dir)).await
}

async fn keep(hub: Arc<Hub>, out: impl Windows, t: Timing, link: impl Fn() -> Result<Link, String>) {
    let mut retry = t.first_retry;
    let mut served: Option<String> = None;
    loop {
        let link = match link() {
            Ok(link) => {
                hub.needs_setup(&out, false);
                if served.as_ref() != Some(&link.url) {
                    hub.forget().await;
                    served = Some(link.url.clone());
                }
                link
            }
            Err(why) => {
                hub.needs_setup(&out, true);
                hub.down(&out, &why).await;
                hub.relink.notified().await;
                continue;
            }
        };
        let connecting =
            tokio_tungstenite::connect_async_tls_with_config(&link.url, None, false, link.connector.clone());
        match tokio::time::timeout(t.connect_within, connecting).await {
            Ok(Ok((ws, _))) => {
                retry = t.first_retry;
                let (mut write, mut read) = ws.split();
                let (tx, mut rx) = mpsc::unbounded_channel::<Outgoing>();
                *hub.out.lock().await = Some(tx);
                let mut ping = tokio::time::interval(t.ping_every);
                let mut heard = SystemTime::now();
                loop {
                    tokio::select! {
                        msg = read.next() => {
                            heard = SystemTime::now();
                            if !take(&hub, &out, msg).await { break }
                        },
                        queued = rx.recv() => {
                            let Some((text, done)) = queued else { break };
                            let mut alive = quiet(heard) < t.ping_every;
                            if !alive
                                && write.send(Message::Ping(Default::default())).await.is_ok()
                                && let Ok(msg) = tokio::time::timeout(t.probe_within, read.next()).await
                            {
                                heard = SystemTime::now();
                                alive = take(&hub, &out, msg).await;
                            }
                            let sent = alive && write.send(Message::Text(text.into())).await.is_ok();
                            let _ = done.send(sent);
                            if !sent { break }
                        },
                        _ = ping.tick() => {
                            if quiet(heard) > t.silent_for || write.send(Message::Ping(Default::default())).await.is_err() {
                                break;
                            }
                        },
                        _ = hub.relink.notified() => break,
                    }
                }
                *hub.out.lock().await = None;
                hub.down(&out, "Нет связи с сервером. Переподключаюсь…").await;
            }
            Ok(Err(tokio_tungstenite::tungstenite::Error::Http(resp)))
                if matches!(resp.status().as_u16(), 401 | 403) =>
            {
                hub.needs_setup(&out, true);
                hub.down(&out, "Сервер не принял токен: вставь новый ключ связи.").await;
                hub.relink.notified().await;
                retry = t.first_retry;
                continue;
            }
            Ok(Err(e)) => hub.down(&out, &unreachable(&e.to_string())).await,
            Err(_) => {
                let why = format!(
                    "Сервер не ответил за {} секунд. Пробую снова…",
                    t.connect_within.as_secs()
                );
                hub.down(&out, &why).await
            }
        }
        tokio::select! {
            _ = tokio::time::sleep(retry) => retry = (retry * 2).min(t.last_retry),
            _ = hub.relink.notified() => retry = t.first_retry,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::{TcpListener, TcpStream};

    #[derive(Debug)]
    enum Out {
        Server(Option<String>, Value),
        Down(String),
        Setup(bool),
    }

    impl Windows for mpsc::UnboundedSender<Out> {
        fn server(&self, to: Option<&str>, ev: &Numbered) {
            let _ = self.send(Out::Server(to.map(str::to_string), ev.ev.clone()));
        }
        fn down(&self, why: &str) {
            let _ = self.send(Out::Down(why.to_string()));
        }
        fn setup(&self, on: bool) {
            let _ = self.send(Out::Setup(on));
        }
    }

    const FAST: Timing = Timing {
        connect_within: Duration::from_secs(2),
        ping_every: Duration::from_secs(10),
        silent_for: Duration::from_secs(30),
        probe_within: Duration::from_secs(1),
        first_retry: Duration::from_millis(20),
        last_retry: Duration::from_millis(20),
    };

    async fn server<F, Fut>(serve: F) -> (String, Arc<AtomicUsize>)
    where
        F: Fn(TcpStream) -> Fut + Send + 'static,
        Fut: Future<Output = ()> + Send + 'static,
    {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("ws://{}/ws?token=t0k", listener.local_addr().unwrap());
        let dials = Arc::new(AtomicUsize::new(0));
        let counted = dials.clone();
        tokio::spawn(async move {
            while let Ok((tcp, _)) = listener.accept().await {
                counted.fetch_add(1, Ordering::SeqCst);
                tokio::spawn(serve(tcp));
            }
        });
        (url, dials)
    }

    fn start(t: Timing, url: String) -> (Arc<Hub>, mpsc::UnboundedReceiver<Out>) {
        let hub = Arc::new(Hub::default());
        let (tx, rx) = mpsc::unbounded_channel();
        let link = move || {
            Ok(Link {
                url: url.clone(),
                connector: None,
            })
        };
        tokio::spawn(keep(hub.clone(), tx, t, link));
        (hub, rx)
    }

    async fn next(rx: &mut mpsc::UnboundedReceiver<Out>) -> Out {
        tokio::time::timeout(Duration::from_secs(5), rx.recv())
            .await
            .expect("событие соединения не пришло")
            .expect("соединение остановилось")
    }

    async fn until_down(rx: &mut mpsc::UnboundedReceiver<Out>) -> String {
        loop {
            if let Out::Down(why) = next(rx).await {
                return why;
            }
        }
    }

    const HELLO: &str = r#"{"type":"hello","version":2,"persona":{"id":"serafima","name":"Сима"}}"#;

    async fn silent(tcp: TcpStream) {
        let mut ws = tokio_tungstenite::accept_async(tcp).await.unwrap();
        ws.send(Message::Text(HELLO.into())).await.unwrap();
        std::future::pending::<()>().await;
    }

    async fn alive(tcp: TcpStream) {
        let mut ws = tokio_tungstenite::accept_async(tcp).await.unwrap();
        ws.send(Message::Text(HELLO.into())).await.unwrap();
        let mut held = None;
        while let Some(Ok(msg)) = ws.next().await {
            let Message::Text(raw) = msg else { continue };
            let asked: Value = serde_json::from_str(&raw).unwrap();
            if let Some(reply) = held.take() {
                ws.send(Message::Text(reply)).await.unwrap();
            }
            let reply = match asked["type"].as_str() {
                Some("memory") => {
                    held = Some(json!({"type": "refused", "message": "память"}).to_string().into());
                    continue;
                }
                Some("chat") => json!({"type": "refused", "message": "длинно"}),
                Some("push") => {
                    for ev in [
                        json!({"type": "picture", "name": "a"}),
                        json!({"type": "sound", "name": "a"}),
                        json!({"type": "cabinet"}),
                        json!({"type": "said", "text": "х"}),
                    ] {
                        ws.send(Message::Text(ev.to_string().into())).await.unwrap();
                    }
                    continue;
                }
                _ => continue,
            };
            ws.send(Message::Text(reply.to_string().into())).await.unwrap();
        }
    }

    async fn hello(rx: &mut mpsc::UnboundedReceiver<Out>) {
        match next(rx).await {
            Out::Server(None, ev) => assert_eq!(ev["type"], "hello"),
            other => panic!("ждала hello, пришло {other:?}"),
        }
    }

    #[tokio::test]
    async fn a_rejected_token_asks_for_setup_and_waits_for_new_settings() {
        for status in ["401 Unauthorized", "403 Forbidden"] {
            let (url, dials) = server(move |mut tcp| async move {
                let mut buf = [0; 4096];
                let _ = tcp.read(&mut buf).await;
                let reply = format!("HTTP/1.1 {status}\r\ncontent-length: 0\r\n\r\n");
                let _ = tcp.write_all(reply.as_bytes()).await;
            })
            .await;
            let (hub, mut rx) = start(FAST, url);
            assert!(matches!(next(&mut rx).await, Out::Setup(true)));
            assert!(until_down(&mut rx).await.contains("не принял токен"));
            tokio::time::sleep(FAST.first_retry * 10).await;
            assert_eq!(
                dials.load(Ordering::SeqCst),
                1,
                "{status}: без новых настроек не переподключается"
            );
            hub.relink.notify_one();
            assert!(until_down(&mut rx).await.contains("не принял токен"));
            assert_eq!(dials.load(Ordering::SeqCst), 2);
        }
    }

    #[tokio::test]
    async fn a_silent_server_is_dropped_and_dialed_again() {
        let (url, dials) = server(silent).await;
        let t = Timing {
            ping_every: Duration::from_millis(50),
            silent_for: Duration::from_millis(200),
            ..FAST
        };
        let (_hub, mut rx) = start(t, url);
        hello(&mut rx).await;
        assert!(until_down(&mut rx).await.starts_with("Нет связи"));
        hello(&mut rx).await;
        assert_eq!(dials.load(Ordering::SeqCst), 2);
    }

    #[tokio::test]
    async fn after_a_quiet_spell_a_message_goes_only_to_a_server_that_answers() {
        let t = Timing {
            ping_every: Duration::from_millis(100),
            ..FAST
        };
        let (url, _) = server(silent).await;
        let (hub, mut rx) = start(t, url);
        hello(&mut rx).await;
        tokio::time::sleep(t.ping_every * 2).await;
        assert!(!hub.send("panel", &json!({"type": "chat", "text": "ты тут?"})).await);
        assert!(until_down(&mut rx).await.starts_with("Нет связи"));

        let (url, _) = server(alive).await;
        let (hub, mut rx) = start(t, url);
        hello(&mut rx).await;
        tokio::time::sleep(t.ping_every * 2).await;
        assert!(hub.send("panel", &json!({"type": "chat", "text": "ты тут?"})).await);
        match next(&mut rx).await {
            Out::Server(Some(to), ev) => assert_eq!((to.as_str(), ev["message"].as_str()), ("panel", Some("длинно"))),
            other => panic!("ждала отказ панели, пришло {other:?}"),
        }
    }

    #[tokio::test]
    async fn new_settings_reconnect_at_once() {
        let (url, dials) = server(alive).await;
        let (hub, mut rx) = start(
            Timing {
                first_retry: Duration::from_secs(30),
                ..FAST
            },
            url,
        );
        hello(&mut rx).await;
        hub.relink.notify_one();
        assert!(until_down(&mut rx).await.starts_with("Нет связи"));
        hub.relink.notify_one();
        hello(&mut rx).await;
        assert_eq!(dials.load(Ordering::SeqCst), 2);
    }

    #[tokio::test]
    async fn replies_go_to_the_window_that_asks() {
        let (url, _) = server(alive).await;
        let (hub, mut rx) = start(FAST, url);
        hello(&mut rx).await;
        let mut seen = vec![];
        for (from, msg) in [("cabinet", "memory"), ("panel", "chat"), ("panel", "push")] {
            assert!(hub.send(from, &json!({"type": msg, "text": "", "query": ""})).await);
            assert!(hub.send("main", &json!({"type": "active"})).await);
            let replies = if msg == "push" { 4 } else { 1 };
            for _ in 0..replies {
                let Out::Server(to, ev) = next(&mut rx).await else {
                    panic!("ждала событие сервера")
                };
                seen.push((ev["type"].as_str().unwrap().to_string(), to));
            }
        }
        let seen: Vec<(&str, Option<&str>)> = seen.iter().map(|(k, to)| (k.as_str(), to.as_deref())).collect();
        assert_eq!(
            seen,
            [
                ("refused", Some("cabinet")),
                ("refused", Some("panel")),
                ("picture", Some("panel")),
                ("sound", Some("panel")),
                ("cabinet", Some("cabinet")),
                ("said", None),
            ]
        );
    }

    #[test]
    fn snapshot_carries_the_latest_state_and_the_feed() {
        let mut c = Cache::default();
        assert!(c.snapshot().is_empty());
        c.absorb(&json!({"type": "hello", "version": 2, "persona": {"id": "serafima", "name": "Сима"}}));
        c.absorb(&json!({"type": "history", "lines": [{"at": "1", "who": "Сима", "text": "привет"}], "deeds": []}));
        c.absorb(&json!({"type": "said", "at": "2", "who": "владелец", "text": "что нового?"}));
        c.absorb(&json!({"type": "persona", "id": "yuzu", "name": "Юдзу"}));
        c.absorb(&json!({"type": "face", "pose": "asking", "light": "full"}));
        c.absorb(&json!({"type": "unread", "count": 2, "first": "1"}));
        c.absorb(&json!({"type": "unread", "count": 1, "first": "2"}));
        c.absorb(&json!({"type": "asks", "items": []}));
        c.absorb(&json!({"type": "secret", "waiting": "GitLab"}));
        let snap = c.snapshot();
        assert_eq!(snap[0]["persona"]["name"], "Юдзу");
        assert_eq!(snap[1]["pose"], "asking", "новое окно аватара сразу в позе");
        assert_eq!(snap[2]["lines"].as_array().unwrap().len(), 2);
        assert_eq!(
            (snap[3]["type"].as_str(), snap[3]["count"].as_u64()),
            (Some("unread"), Some(1)),
            "новое окно знает непрочитанное после ленты, к которой оно относится"
        );
        assert_eq!(snap[4]["type"], "asks");
        assert_eq!(snap[5]["waiting"], "GitLab");
        c.absorb(&json!({"type": "hello", "version": 2, "persona": {"id": "serafima", "name": "Сима"}}));
        assert!(c.snapshot().iter().all(|e| e["type"] != "secret"));
    }
}
