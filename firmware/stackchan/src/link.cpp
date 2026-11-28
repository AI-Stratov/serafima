// Связь с сервером Симы.
#include "link.h"

#include <ESPmDNS.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <mbedtls/sha256.h>

#include <string>

#include "config.h"
#include "hearing.h"
#include "heap.h"
#include "pairing.h"
#include "sound.h"
#include "ws.h"

namespace uplink {

namespace {

enum class Outcome : uint8_t { Dropped, Rejected, WrongServer, Failed };

QueueHandle_t queue = nullptr;
QueueHandle_t touches = nullptr;
QueueHandle_t speeches = nullptr;

struct Speech {
    uint8_t* wav;
    uint32_t len;
    uint32_t session;
};
/// Номер текущей сессии связи; 0 - связи нет.
volatile uint32_t sessionNow = 0;
uint32_t sessions = 0;
volatile sima::Link current = sima::Link::NoWifi;
volatile sima::Room roomNow = sima::Room::Unknown;
Settings saved;
sima::Pairing pairing;
sima::Endpoint endpoint;
uint8_t pin[32];
uint8_t frame[cfg::kFrameKeep + 1];
bool mdnsStarted = false;
sima::VoiceHold voiceHold;
Incoming heldVoice;

bool resolve(IPAddress& ip) {
    const std::string& host = endpoint.host;
    if (ip.fromString(host.c_str())) return true;
    if (host.size() > 6 && host.compare(host.size() - 6, 6, ".local") == 0) {
        if (!mdnsStarted) mdnsStarted = MDNS.begin("sima-stackchan");
        ip = MDNS.queryHost(host.substr(0, host.size() - 6).c_str(), 3000);
        return ip != IPAddress();
    }
    return WiFi.hostByName(host.c_str(), ip) == 1;
}

/// Цепочка не проверяется, вместо неё сверяется SHA-256 предъявленного сертификата: рукопожатие уже доказало, что у сервера есть его ключ.
bool pinned(WiFiClientSecure& client) {
    const mbedtls_x509_crt* cert = client.getPeerCertificate();
    if (!cert) return false;
    uint8_t digest[32];
    if (mbedtls_sha256_ret(cert->raw.p, cert->raw.len, digest, 0) != 0) return false;
    uint8_t diff = 0;
    for (int i = 0; i < 32; ++i) diff |= digest[i] ^ pin[i];
    return diff == 0;
}

bool readExact(WiFiClientSecure& client, uint8_t* buf, size_t len, uint32_t deadline) {
    size_t got = 0;
    while (got < len) {
        if (!client.connected() || static_cast<int32_t>(millis() - deadline) > 0) return false;
        int n = client.available() > 0 ? client.read(buf + got, len - got) : 0;
        if (n > 0) {
            got += static_cast<size_t>(n);
        } else {
            delay(5);
        }
    }
    return true;
}

bool readLine(WiFiClientSecure& client, std::string& line, uint32_t deadline) {
    line.clear();
    uint8_t c;
    while (readExact(client, &c, 1, deadline)) {
        if (c == '\n') return true;
        if (c != '\r' && line.size() < 512) line.push_back(static_cast<char>(c));
    }
    return false;
}

bool send(WiFiClientSecure& client, uint8_t opcode, const uint8_t* payload, size_t len) {
    uint8_t out[125 + 14];
    if (len > 125) return false;
    uint32_t r = esp_random();
    uint8_t mask[4] = {static_cast<uint8_t>(r), static_cast<uint8_t>(r >> 8), static_cast<uint8_t>(r >> 16),
                       static_cast<uint8_t>(r >> 24)};
    size_t n = sima::ws::encodeFrame(opcode, payload, len, mask, out);
    return client.write(out, n) == n;
}

/// Большой кадр уходит кусками из PSRAM: целиком во внутренней памяти его не собрать.
bool sendLong(WiFiClientSecure& client, uint8_t opcode, const uint8_t* payload, size_t len) {
    uint32_t r = esp_random();
    uint8_t mask[4] = {static_cast<uint8_t>(r), static_cast<uint8_t>(r >> 8), static_cast<uint8_t>(r >> 16),
                       static_cast<uint8_t>(r >> 24)};
    uint8_t head[14];
    size_t h = sima::ws::encodeHeader(opcode, len, mask, head);
    if (client.write(head, h) != h) return false;
    uint8_t piece[512];
    for (size_t at = 0; at < len; at += sizeof(piece)) {
        size_t n = len - at < sizeof(piece) ? len - at : sizeof(piece);
        memcpy(piece, payload + at, n);
        sima::ws::maskBytes(piece, n, mask, at);
        if (client.write(piece, n) != n) return false;
    }
    return true;
}

/// Обещание звука и следом его кадры; запись освобождается в любом случае.
bool sendSpeech(WiFiClientSecure& client, Speech s) {
    heapReport("окно голоса: перед отправкой");
    uint32_t bytes = s.wav ? s.len : 0;
    std::string msg = sima::speechMessage(bytes);
    bool ok = send(client, sima::ws::Text, reinterpret_cast<const uint8_t*>(msg.data()), msg.size());
    uint32_t start = millis();
    for (size_t at = 0; ok && s.wav && at < s.len; at += cfg::kSpeechFrame) {
        size_t n = s.len - at < cfg::kSpeechFrame ? s.len - at : cfg::kSpeechFrame;
        ok = sendLong(client, sima::ws::Binary, s.wav + at, n);
    }
    free(s.wav);
    Serial.printf("окно голоса: %u байт за %lu мс\n", static_cast<unsigned>(bytes),
                  static_cast<unsigned long>(millis() - start));
    heapReport("окно голоса: после отправки");
    return ok;
}

void forgetSpeech() {
    Speech s;
    while (xQueueReceive(speeches, &s, 0) == pdTRUE) free(s.wav);
}

/// Текст в PSRAM; не хватило памяти - событие без текста.
char* copyText(const std::string& text) {
    if (text.empty()) return nullptr;
    size_t n = sima::fitUtf8(text, cfg::kVoiceTextMax);
    auto* out = static_cast<char*>(heap_caps_malloc(n + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!out) return nullptr;
    memcpy(out, text.data(), n);
    out[n] = 0;
    return out;
}

Incoming incoming(const sima::Event& ev) {
    Incoming in{};
    in.kind = ev.kind;
    in.pose = ev.pose;
    in.light = ev.light;
    in.reaction = ev.reaction;
    in.yields = ev.yields;
    in.seconds = ev.seconds;
    in.count = ev.count;
    in.session = sessionNow;
    if (ev.kind == sima::Event::Kind::Sleep) {
        in.clock = ev.sleep.now;
        if (ev.sleep.count > 0) {
            size_t bytes = ev.sleep.count * sizeof(sima::Window);
            in.windows = static_cast<sima::Window*>(heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
            if (!in.windows) {
                in.kind = sima::Event::Kind::Other;
            } else {
                memcpy(in.windows, ev.sleep.windows, bytes);
                in.windowCount = ev.sleep.count;
            }
        }
    }
    in.chars = static_cast<uint16_t>(ev.chars > 0xFFFF ? 0xFFFF : ev.chars);
    in.text = copyText(ev.text);
    in.atMs = millis();
    return in;
}

void push(Incoming& in) {
    if (xQueueSend(queue, &in, 0) == pdTRUE) return;
    Incoming dropped;
    if (xQueueReceive(queue, &dropped, 0) == pdTRUE) dispose(dropped);
    if (xQueueSend(queue, &in, 0) != pdTRUE) dispose(in);
}

void release(uint8_t* sound, uint32_t len) {
    voiceHold.done();
    heldVoice.sound = sound;
    heldVoice.soundLen = len;
    push(heldVoice);
}

bool drain(WiFiClientSecure& client, uint64_t rest) {
    uint8_t sink[256];
    while (rest > 0) {
        size_t chunk = rest < sizeof(sink) ? static_cast<size_t>(rest) : sizeof(sink);
        if (!readExact(client, sink, chunk, millis() + cfg::kConnectWithinMs)) return false;
        rest -= chunk;
    }
    return true;
}

/// Звук читается сразу в PSRAM: внутренняя память нужна mbedTLS.
bool hear(WiFiClientSecure& client, size_t len) {
    uint32_t start = millis();
    auto* buf = static_cast<uint8_t*>(heap_caps_malloc(len, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!buf) {
        Serial.printf("голос: нет %u байт в PSRAM, только подпись\n", static_cast<unsigned>(len));
        release(nullptr, 0);
        return drain(client, len);
    }
    if (!readExact(client, buf, len, start + cfg::kConnectWithinMs)) {
        free(buf);
        voiceHold.done();
        dispose(heldVoice);
        return false;
    }
    Serial.printf("голос: %u байт за %lu мс\n", static_cast<unsigned>(len), static_cast<unsigned long>(millis() - start));
    release(buf, static_cast<uint32_t>(len));
    return true;
}

bool upgrade(WiFiClientSecure& client, int& code) {
    uint8_t nonce[16];
    esp_fill_random(nonce, sizeof(nonce));
    std::string request = sima::ws::upgradeRequest(endpoint.host, endpoint.port, endpoint.path, pairing.token,
                                                   sima::ws::base64(nonce, sizeof(nonce)));
    if (client.write(reinterpret_cast<const uint8_t*>(request.data()), request.size()) != request.size()) return false;
    uint32_t deadline = millis() + cfg::kConnectWithinMs;
    std::string line;
    if (!readLine(client, line, deadline)) return false;
    code = sima::ws::statusCode(line);
    while (readLine(client, line, deadline)) {
        if (line.empty()) return true;
    }
    return false;
}

/// Один кадр сервера; длинный читается до конца, но в памяти остаётся только его начало. Обещанный звук - исключение, он читается целиком.
bool receive(WiFiClientSecure& client) {
    uint8_t head[14];
    uint32_t deadline = millis() + cfg::kConnectWithinMs;
    if (!readExact(client, head, 2, deadline)) return false;
    size_t extra = (head[1] & 0x7F) == 126 ? 2 : (head[1] & 0x7F) == 127 ? 8 : 0;
    if (head[1] & 0x80) extra += 4;
    if (extra && !readExact(client, head + 2, extra, deadline)) return false;
    sima::ws::Header h;
    if (!sima::ws::parseHeader(head, 2 + extra, h)) return false;
    bool late = false;
    sima::Intake what = voiceHold.frame(h, cfg::kSoundMax, late);
    if (late) release(nullptr, 0);
    if (what == sima::Intake::Sound) return hear(client, static_cast<size_t>(h.length));
    if (what == sima::Intake::Skip) return drain(client, h.length);
    size_t keep = h.length < cfg::kFrameKeep ? static_cast<size_t>(h.length) : cfg::kFrameKeep;
    if (!readExact(client, frame, keep, deadline)) return false;
    if (!drain(client, h.length - keep)) return false;
    switch (h.opcode) {
        case sima::ws::Text: {
            if (!h.fin) break;
            sima::Event ev;
            frame[keep] = 0;
            if (!sima::parseEvent(reinterpret_cast<const char*>(frame), keep, static_cast<size_t>(h.length), ev) ||
                ev.kind == sima::Event::Kind::Other) {
                break;
            }
            if (ev.kind == sima::Event::Kind::Voice && ev.audio > 0) {
                heldVoice = incoming(ev);
                voiceHold.hold(ev.audio);
            } else {
                Incoming in = incoming(ev);
                push(in);
            }
            break;
        }
        case sima::ws::Ping:
            send(client, sima::ws::Pong, frame, keep);
            break;
        case sima::ws::Close:
            send(client, sima::ws::Close, nullptr, 0);
            return false;
        default:
            break;
    }
    return true;
}

Outcome session(bool& reached) {
    reached = false;
    IPAddress ip;
    if (!resolve(ip)) return Outcome::Failed;
    WiFiClientSecure client;
    client.setInsecure();
    client.setHandshakeTimeout(cfg::kConnectWithinMs / 1000);
    heapReport("перед TLS");
    if (!client.connect(ip, endpoint.port, cfg::kConnectWithinMs)) return Outcome::Failed;
    if (!pinned(client)) {
        client.stop();
        return Outcome::WrongServer;
    }
    int code = 0;
    if (!upgrade(client, code)) return Outcome::Failed;
    if (code == 401 || code == 403) return Outcome::Rejected;
    if (code != 101) return Outcome::Failed;
    reached = true;
    if (voiceHold.held()) dispose(heldVoice);
    voiceHold.reset();
    xQueueReset(touches);
    forgetSpeech();
    if (++sessions == 0) ++sessions;
    sessionNow = sessions;
    current = sima::Link::Online;
    sima::Room roomSent = sima::Room::Unknown;
    uint32_t heard = millis();
    uint32_t pinged = heard;
    while (WiFi.status() == WL_CONNECTED && client.connected()) {
        if (client.available() > 0) {
            if (!receive(client)) break;
            heard = millis();
            continue;
        }
        sima::Touch touch;
        if (xQueueReceive(touches, &touch, 0) == pdTRUE) {
            std::string msg = sima::touchMessage(touch);
            if (!send(client, sima::ws::Text, reinterpret_cast<const uint8_t*>(msg.data()), msg.size())) break;
        }
        Speech said;
        if (xQueueReceive(speeches, &said, 0) == pdTRUE) {
            if (!sima::sameSession(said.session, sessionNow)) {
                Serial.println("окно голоса: запись из прошлой сессии связи, не отправляю");
                free(said.wav);
            } else if (!sendSpeech(client, said)) {
                break;
            }
        }
        sima::Room level = roomNow;
        if (level != sima::Room::Unknown && level != roomSent) {
            std::string msg = sima::roomMessage(level);
            if (!send(client, sima::ws::Text, reinterpret_cast<const uint8_t*>(msg.data()), msg.size())) break;
            roomSent = level;
        }
        uint32_t now = millis();
        if (now - heard > cfg::kSilentForMs) break;
        if (now - pinged >= cfg::kPingEveryMs) {
            if (!send(client, sima::ws::Ping, nullptr, 0)) break;
            pinged = now;
        }
        delay(20);
    }
    sessionNow = 0;
    client.stop();
    return Outcome::Dropped;
}

void run(void*) {
    uint32_t retry = 1000;
    for (;;) {
        if (WiFi.status() != WL_CONNECTED) {
            current = sima::Link::NoWifi;
            uint32_t start = millis();
            while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) delay(250);
            if (WiFi.status() != WL_CONNECTED) WiFi.reconnect();
            continue;
        }
        current = sima::Link::Connecting;
        bool reached = false;
        Outcome outcome = session(reached);
        uint32_t wait = retry;
        if (outcome == Outcome::Rejected) {
            current = sima::Link::Rejected;
            wait = 10 * 60 * 1000;
        } else if (outcome == Outcome::WrongServer) {
            current = sima::Link::WrongServer;
            wait = 5 * 60 * 1000;
        } else {
            current = sima::Link::Connecting;
        }
        retry = reached ? 1000 : (retry * 2 > cfg::kRetryMaxMs ? cfg::kRetryMaxMs : retry * 2);
        delay(wait);
    }
}

}  // namespace

void begin(const Settings& settings) {
    saved = settings;
    std::string error;
    if (!sima::parsePairing(saved.key.c_str(), pairing, error) || !sima::parseEndpoint(pairing.url, endpoint) ||
        !sima::parseFingerprint(pairing.fingerprint, pin)) {
        current = sima::Link::Rejected;
        return;
    }
    queue = xQueueCreate(8, sizeof(Incoming));
    touches = xQueueCreate(4, sizeof(sima::Touch));
    speeches = xQueueCreate(1, sizeof(Speech));
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(saved.ssid.c_str(), saved.password.c_str());
    xTaskCreatePinnedToCore(run, "link", 12288, nullptr, 1, nullptr, 0);
}

bool next(Incoming& out) {
    return queue && xQueueReceive(queue, &out, 0) == pdTRUE;
}

sima::Link state() {
    return current;
}

void touch(sima::Touch t) {
    if (touches && current == sima::Link::Online) xQueueSend(touches, &t, 0);
}

void room(sima::Room r) {
    roomNow = r;
}

void speech(uint8_t* wav, uint32_t len, uint32_t session) {
    Speech s{wav, len, session};
    if (!speeches || !sima::sameSession(session, sessionNow) || xQueueSend(speeches, &s, 0) != pdTRUE) free(wav);
}

}  // namespace uplink

void dispose(Incoming& in) {
    free(in.text);
    free(in.sound);
    free(in.windows);
    in.text = nullptr;
    in.sound = nullptr;
    in.windows = nullptr;
}
