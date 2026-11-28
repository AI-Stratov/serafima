// Тело Симы на StackChan: связь с сервером, лицо, голова и свет по позе от сервера, касания и свет в комнате - серверу.
#include <M5Unified.h>

#include "behavior.h"
#include "body.h"
#include "captions.h"
#include "config.h"
#include "ear.h"
#include "face.h"
#include "front.h"
#include "gestures.h"
#include "head.h"
#include "heap.h"
#include "link.h"
#include "motion.h"
#include "pairing.h"
#include "portal.h"
#include "power.h"
#include "sense.h"
#include "settings.h"
#include "touch.h"
#include "voice.h"
#include "wall.h"

/// Просьба открыть настройку переживает перезагрузку: настройка идёт с чистого старта, без лица и связи в фоне.
RTC_NOINIT_ATTR uint32_t setupAsked;

namespace {

const uint32_t kSetupMagic = 0x5E7A5E7A;
const uint32_t kOnlineNoteMs = 3000;
/// Фраза реакции висит не меньше этого, даже если сама реакция короче: её надо успеть прочесть.
const uint32_t kReactNoteMs = 2500;
/// Реплика без звука висит столько; со звуком - пока он звучит, и в обоих случаях ещё хвост, чтобы дочитать.
const uint32_t kVoiceNoteMs = 4000;
const uint32_t kVoiceTailMs = 2000;
Settings settings;
sima::Pose pose = sima::Pose::Waiting;
sima::Light light = sima::Light::Full;
sima::Surroundings around;
sima::OfflineRest rest;
sima::BedTime bed;
sima::Look look;
sima::Choreographer choreo;
sima::Link shownLink = sima::Link::NoWifi;
bool linkShown = false;
bool headBorrowed = false;
bool applied = false;
uint32_t checkedMs = 0;
uint32_t touchedMs = 0;
bool touchedOnce = false;
bool listening = false;
/// Реакция, пришедшая так скоро после своего касания, - ответ на него.
const uint32_t kOwnTouchMs = 3000;
sima::Motion motion;
uint32_t motionMs = 0;
const uint32_t kMotionEveryMs = 50;
uint32_t noteUntil = 0;
String standing;
bool standingError = false;

const char* voiced(bool sounds, bool heard, bool busy) {
    if (sounds) return "звучит";
    if (!heard) return "пришла без звука";
    if (busy) return "микрофон слушает, звук отброшен";
    return "звук не сыгран";
}

void note(const String& text, bool error, uint32_t nowMs, uint32_t forMs) {
    face::caption(text, error);
    noteUntil = forMs ? nowMs + forMs : 0;
}

/// Голова двигается, только когда жест сменился: связь, которая то пропадает, то возвращается, не дёргает её каждый раз.
void apply(uint32_t nowMs) {
    sima::Look was = look;
    look = sima::lookFor(pose, light, around);
    face::show(look, nowMs);
    body::light(look.led, look.ledBreath, look.ledForMs, nowMs);
    bool moved = !applied || headBorrowed || look.gesture != was.gesture || look.idle != was.idle || look.torque != was.torque;
    applied = true;
    if (!moved) return;
    if (look.gesture != sima::Gesture::None) body::torque(true);
    choreo.play(look.gesture, look.idle, look.torque, nowMs);
    headBorrowed = false;
}

void react(const Incoming& in, uint32_t nowMs) {
    sima::Reacting r;
    if (!sima::reactionFor(in.reaction, r)) return;
    face::react(r.face, r.ms, nowMs, r.look, touchedOnce && nowMs - touchedMs < kOwnTouchMs);
    if (in.text) note(in.text, false, nowMs, r.ms > kReactNoteMs ? r.ms : kReactNoteMs);
    if (r.gesture != sima::Gesture::None && sima::movesHead(look) && !ear::busy()) {
        body::torque(true);
        choreo.play(r.gesture, false, true, nowMs);
        headBorrowed = true;
    }
}

void onEvent(Incoming& in, uint32_t nowMs) {
    face::mark(in.atMs);
    switch (in.kind) {
        case sima::Event::Kind::Face:
            if (!sima::faceChanges(pose, light, in.pose, in.light)) break;
            pose = in.pose;
            light = in.light;
            apply(nowMs);
            break;
        case sima::Event::Kind::React:
            react(in, nowMs);
            break;
        case sima::Event::Kind::Spoke:
            face::talk(in.chars, nowMs);
            break;
        case sima::Event::Kind::Hello:
            face::unread(0);
            break;
        case sima::Event::Kind::Unread:
            face::unread(in.count);
            break;
        case sima::Event::Kind::Sleep:
        {
            sima::SleepPlan plan;
            plan.now = in.clock;
            for (uint8_t i = 0; i < in.windowCount && i < sima::kSleepWindows; ++i) plan.windows[plan.count++] = in.windows[i];
            wall::sync(plan.now);
            if (bed.set(plan)) bedtime::save(bed.plan());
            checkedMs = nowMs - 1000;
            break;
        }
        case sima::Event::Kind::Listen:
            if (ear::busy()) break;
            if (around.resting || !look.lively) {
                uplink::speech(nullptr, 0, in.session);
                break;
            }
            voice::hush();
            face::hush();
            face::react(sima::Face::Listen, in.seconds * 1000, nowMs, true, true);
            listening = ear::start(in.seconds, in.session, nowMs);
            if (!listening) face::react(sima::Face::Listen, 1, nowMs, true, true);
            break;
        case sima::Event::Kind::Voice: {
            bool heard = in.sound != nullptr;
            bool busy = ear::busy();
            if (busy) {
                free(in.sound);
                in.sound = nullptr;
            }
            uint32_t ms = in.sound ? voice::play(in.sound, in.soundLen, in.yields, nowMs) : 0;
            in.sound = nullptr;
            Serial.printf("реплика%s: %s\n", in.yields ? " на касание" : "", voiced(ms, heard, busy));
            if (ms) face::speak(ms, nowMs);
            if (in.text && (ms || !in.yields)) note(in.text, false, nowMs, (ms ? ms : kVoiceNoteMs) + kVoiceTailMs);
            break;
        }
        default:
            break;
    }
    dispose(in);
}

/// Раз в секунду: присутствие и связь меняют вид, даже если сервер молчит.
void checkSurroundings(uint32_t nowMs) {
    if (nowMs - checkedMs < 1000) return;
    checkedMs = nowMs;
    sima::Link link = uplink::state();
    bool online = link == sima::Link::Online;
    bool rested = rest.resting(online, nowMs);
    sima::Surroundings now = sima::surroundings(sense::presence(nowMs), online, rested, bed, wall::epoch());
    bool restChanged = now.resting != around.resting;
    if (now.presence != around.presence || now.online != around.online || restChanged) {
        around = now;
        apply(nowMs);
    }
    if (linkShown && link == shownLink && !restChanged) return;
    linkShown = true;
    shownLink = link;
    if (online) {
        standing = "";
        standingError = false;
        note(sima::linkLine(link).c_str(), false, nowMs, kOnlineNoteMs);
    } else {
        standing = around.resting ? "" : sima::linkLine(link).c_str();
        standingError = sima::linkBroken(link);
        note(standing, standingError, nowMs, 0);
    }
}

void told(sima::Touch t) {
    touchedMs = millis();
    touchedOnce = true;
    uplink::touch(t);
}

/// Касание только сообщается серверу: реакцию на всех телах сразу выбирает он.
void onTouch(uint32_t nowMs) {
    auto t = M5.Touch.getDetail();
    if (t.wasPressed()) {
        sense::touched(nowMs);
        rest.touched(nowMs);
        checkedMs = nowMs - 1000;
    }
    if (t.wasHold()) {
        setupAsked = kSetupMagic;
        ESP.restart();
    }
    if (t.wasClicked() || t.wasFlicked() || t.wasDragged()) {
        sense::touched(nowMs);
        told(sima::screenTouch(t.base_x, t.base_y, !t.wasClicked()));
    }
    if (head::stroked(nowMs)) {
        sense::touched(nowMs);
        told(sima::Touch::Pet);
    }
}

/// Свет в комнате только сообщается серверу: свет экрана решает он. Поднесённая рука - касание, как тычок.
void onFront(uint32_t nowMs) {
    front::Sensed s = front::tick(nowMs);
    if (s.room != sima::Room::Unknown) uplink::room(s.room);
    if (!s.near) return;
    sense::touched(nowMs);
    rest.touched(nowMs);
    checkedMs = nowMs - 1000;
    told(sima::Touch::Near);
}

/// Тряска и положение - касания серверу. Пока свои сервы двигают голову, датчик не слушается: иначе тело трясёт само себя.
void onMotion(uint32_t nowMs) {
    if (!M5.Imu.isEnabled() || nowMs - motionMs < kMotionEveryMs) return;
    motionMs = nowMs;
    if (choreo.moving(nowMs)) {
        motion.quiet();
        return;
    }
    float x, y, z;
    M5.Imu.getAccel(&x, &y, &z);
    sima::Touch t;
    bool touched = motion.feed(x, y, z, nowMs, t);
    face::turn(motion.turn());
    if (!touched) return;
    Serial.printf("ИМУ: касание %u, ускорение %.2f %.2f %.2f\n", static_cast<unsigned>(t), x, y, z);
    sense::touched(nowMs);
    rest.touched(nowMs);
    checkedMs = nowMs - 1000;
    told(t);
}

const char* started() {
    switch (esp_reset_reason()) {
        case ESP_RST_POWERON:
            return "включение питания";
        case ESP_RST_BROWNOUT:
            return "просадка питания";
        case ESP_RST_SW:
            return "перезапуск прошивкой";
        case ESP_RST_PANIC:
            return "сбой прошивки";
        case ESP_RST_INT_WDT:
        case ESP_RST_TASK_WDT:
        case ESP_RST_WDT:
            return "сторожевой таймер";
        case ESP_RST_DEEPSLEEP:
            return "выход из сна";
        default:
            return "сброс";
    }
}

/// Палец на экране при включении три секунды - вход в настройку, даже если ключ уже есть.
bool heldAtBoot() {
    M5.update();
    if (!M5.Touch.getDetail().isPressed()) return false;
    M5.Display.setBrightness(255);
    M5.Display.setFont(&fonts::efontCN_16);
    M5.Display.setTextColor(TFT_WHITE, TFT_BLACK);
    M5.Display.setTextDatum(textdatum_t::middle_center);
    M5.Display.drawString("Держи палец - откроется настройка", M5.Display.width() / 2, M5.Display.height() / 2);
    uint32_t start = millis();
    while (millis() - start < cfg::kSetupHoldMs) {
        M5.update();
        if (!M5.Touch.getDetail().isPressed()) {
            M5.Display.fillScreen(TFT_BLACK);
            return false;
        }
        delay(20);
    }
    return true;
}

}  // namespace

void setup() {
    auto config = M5.config();
    config.internal_spk = true;
    config.internal_mic = true;
    config.serial_baudrate = 115200;
    Serial.setTxBufferSize(cfg::kLogKeep);
    M5.begin(config);
    Serial.printf("запуск: %s\n", started());
    heapReport("старт");
    M5.Touch.setHoldThresh(cfg::kSetupHoldMs);
    settings = Settings::load();
    bool asked = setupAsked == kSetupMagic;
    setupAsked = 0;
    if (!settings.complete() || asked || heldAtBoot()) portal::run(settings, "");
    sima::Pairing pairing;
    std::string why;
    if (!sima::parsePairing(settings.key.c_str(), pairing, why)) portal::run(settings, why.c_str());
    face::begin();
    heapReport("лицо");
    body::begin();
    head::begin();
    sense::begin();
    front::begin();
    power::begin();
    uplink::begin(settings);
    bed.set(bedtime::load());
    around = sima::surroundings(sima::Presence::Unknown, false, false, bed, wall::epoch());
    apply(millis());
}

void loop() {
    M5.update();
    uint32_t now = millis();
    sense::tick(now);
    Incoming in;
    while (uplink::next(in)) onEvent(in, now);
    checkSurroundings(now);
    onTouch(now);
    onFront(now);
    onMotion(now);
    if (noteUntil && static_cast<int32_t>(now - noteUntil) >= 0) note(standing, standingError, now, 0);
    if (face::reactionOver(now) && headBorrowed) {
        choreo.play(look.gesture, look.idle, look.torque, now);
        headBorrowed = false;
    }
    sima::HeadPose pose;
    if (!ear::busy() && choreo.tick(now, pose)) body::pose(pose);
    if (choreo.releaseDue(now)) body::torque(false);
    face::tick(now);
    body::tick(now);
    if (body::servosAppeared()) {
        body::torque(true);
        choreo.play(look.gesture, look.idle, look.torque, now);
    }
    ear::tick(now);
    if (listening && !ear::busy()) {
        listening = false;
        face::react(sima::Face::Listen, 1, now, true, true);
    }
    voice::tick(now);
    power::tick(now);
    delay(20);
}
