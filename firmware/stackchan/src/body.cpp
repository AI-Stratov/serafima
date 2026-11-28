// Сервы и светодиоды тела.
#include "body.h"

#include <M5Unified.h>

#include "config.h"
#include "servo.h"
#include "settings.h"

/// Сколько байт пришло на опрос серв перед программным перезапуском: после него журнал прошлого запуска уже не прочесть.
RTC_NOINIT_ATTR uint32_t silentMark;
RTC_NOINIT_ATTR uint32_t silentHeard[2];

namespace body {

namespace {

const uint32_t kSilentMagic = 0x5E7051E7;

const uint32_t kI2cHz = 100000;
const uint8_t kRegVersion = 0x02;
const uint8_t kRegGpioMode = 0x03;
const uint8_t kRegGpioOut = 0x05;
const uint8_t kRegPullUp = 0x09;
const uint8_t kRegPullDown = 0x0B;
const uint8_t kRegDrive = 0x13;
const uint8_t kRegLedCfg = 0x24;
const uint8_t kRegLedRam = 0x30;

const uint8_t kScsPing = 0x01;
const uint8_t kScsRead = 0x02;
const uint8_t kScsWrite = 0x03;
const uint8_t kScsMinLimit = 9;
const uint8_t kScsMaxLimit = 11;
const uint8_t kScsTorque = 40;
const uint8_t kScsGoal = 42;
const uint8_t kScsLock = 48;
const uint8_t kScsPosition = 56;
/// Сколько занимает остановка серва на месте после упора, мс.
const uint16_t kHoldMs = 20;

/// Журнал нагрузки идёт не чаще этого, с пиками между строками, и молчит, пока замер не меняется: по нему на железе подбираются пороги защиты.
const uint32_t kTraceEveryMs = 250;

struct Axis {
    uint8_t id;
    int zero;
    int16_t lo;
    int16_t hi;
    int factory;
    bool present;
    int goal;
    int peakLoad;
    int peakCurrent;
    uint32_t traceMs;
    sima::StallGuard guard;
    sima::ServoSample traced{-1, -1, -1};
};

Axis yaw{cfg::kYawId, cfg::kYawZero, cfg::kYawMin, cfg::kYawMax, cfg::kYawZero, false, 0, 0, 0, 0, {}};
Axis pitch{cfg::kPitchId, cfg::kPitchZero, cfg::kPitchMin, cfg::kPitchMax, cfg::kPitchZero, false, 0, 0, 0, 0, {}};
bool started = false;

bool expander = false;
bool servos = false;
bool appeared = false;
sima::ServoSearch search;
sima::Rgb color;
bool breathing = false;
uint32_t lightUntil = 0;
uint32_t lastLightMs = 0;

/// Регистры PY32 парные: младший байт - выводы 0-7, старший - 8-15.
void expanderBit(uint8_t reg, uint8_t pin, bool on) {
    uint8_t r = reg + (pin >= 8 ? 1 : 0);
    uint8_t mask = 1 << (pin % 8);
    if (on) {
        M5.In_I2C.bitOn(cfg::kExpanderAddr, r, mask, kI2cHz);
    } else {
        M5.In_I2C.bitOff(cfg::kExpanderAddr, r, mask, kI2cHz);
    }
}

void paint(uint8_t r, uint8_t g, uint8_t b) {
    if (!expander) return;
    uint16_t c = static_cast<uint16_t>(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
    uint8_t data[cfg::kLedCount * 2];
    for (int i = 0; i < cfg::kLedCount; ++i) {
        data[i * 2] = static_cast<uint8_t>(c & 0xFF);
        data[i * 2 + 1] = static_cast<uint8_t>(c >> 8);
    }
    M5.In_I2C.writeRegister(cfg::kExpanderAddr, kRegLedRam, data, sizeof(data), kI2cHz);
    M5.In_I2C.bitOn(cfg::kExpanderAddr, kRegLedCfg, 1 << 6, kI2cHz);
}

bool startExpander(int attempts) {
    for (int attempt = 0; attempt < attempts; ++attempt) {
        uint8_t version = M5.In_I2C.readRegister8(cfg::kExpanderAddr, kRegVersion, kI2cHz);
        if (version != 0 && version != 0xFF) {
            expanderBit(kRegGpioMode, cfg::kServoPowerPin, true);
            expanderBit(kRegPullDown, cfg::kServoPowerPin, false);
            expanderBit(kRegPullUp, cfg::kServoPowerPin, true);
            expanderBit(kRegGpioOut, cfg::kServoPowerPin, true);
            expanderBit(kRegGpioMode, cfg::kLedPin, true);
            expanderBit(kRegPullDown, cfg::kLedPin, false);
            expanderBit(kRegPullUp, cfg::kLedPin, true);
            expanderBit(kRegDrive, cfg::kLedPin, false);
            M5.In_I2C.writeRegister8(cfg::kExpanderAddr, kRegLedCfg, cfg::kLedCount, kI2cHz);
            return true;
        }
        if (attempt + 1 < attempts) delay(200);
    }
    return false;
}

uint8_t sent[16];
uint8_t sentLen = 0;
size_t heard = 0;
size_t heardYaw = 0;
size_t heardPitch = 0;

void scsSend(uint8_t id, uint8_t instruction, const uint8_t* params, uint8_t len) {
    while (Serial1.available()) Serial1.read();
    sent[0] = 0xFF;
    sent[1] = 0xFF;
    sent[2] = id;
    sent[3] = static_cast<uint8_t>(len + 2);
    sent[4] = instruction;
    uint8_t sum = id + len + 2 + instruction;
    for (uint8_t i = 0; i < len; ++i) {
        sent[5 + i] = params[i];
        sum += params[i];
    }
    sent[5 + len] = static_cast<uint8_t>(~sum);
    sentLen = 6 + len;
    Serial1.write(sent, sentLen);
    Serial1.flush();
}

/// Ответ SCS: FF FF, номер, длина, ошибка, данные, сумма. Если адаптер тела возвращает в приём собственный пакет, он совпадает с ответом по форме, поэтому отсеивается сравнением с отправленным.
int scsReply(uint8_t id, uint8_t* data, uint8_t len) {
    uint8_t raw[40];
    size_t got = 0;
    size_t frame = 6 + len;
    uint32_t deadline = millis() + 20;
    while (got < sizeof(raw) && static_cast<int32_t>(millis() - deadline) < 0) {
        if (Serial1.available()) raw[got++] = Serial1.read();
        for (size_t at = 0; at + frame <= got; ++at) {
            const uint8_t* f = raw + at;
            if (f[0] != 0xFF || f[1] != 0xFF || f[2] != id || f[3] != len + 2) continue;
            if (frame == sentLen && memcmp(f, sent, frame) == 0) continue;
            uint8_t check = 0;
            for (size_t i = 2; i < frame - 1; ++i) check += f[i];
            if (static_cast<uint8_t>(~check) != f[frame - 1]) continue;
            if (len) memcpy(data, f + 5, len);
            heard = got;
            return len;
        }
    }
    heard = got;
    return -1;
}

int scsReadWord(uint8_t id, uint8_t reg) {
    uint8_t params[2] = {reg, 2};
    scsSend(id, kScsRead, params, 2);
    uint8_t data[2];
    if (scsReply(id, data, 2) != 2) return -1;
    return (data[0] << 8) | data[1];
}

void scsWrite(uint8_t id, uint8_t reg, const uint8_t* data, uint8_t len) {
    uint8_t params[8] = {reg};
    memcpy(params + 1, data, len);
    scsSend(id, kScsWrite, params, len + 1);
}

/// Прежняя прошивка могла оставить серву в режиме вращения: тогда пределы угла нулевые и команды позиции она не слушает.
void positionMode(uint8_t id) {
    int lo = scsReadWord(id, kScsMinLimit);
    int hi = scsReadWord(id, kScsMaxLimit);
    if (lo != 0 || hi != 0) return;
    const uint8_t unlock = 0, lock = 1;
    const uint8_t limits[4] = {0, 0, 0x03, 0xFF};
    scsWrite(id, kScsLock, &unlock, 1);
    scsWrite(id, kScsMinLimit, limits, 4);
    scsWrite(id, kScsLock, &lock, 1);
    Serial.printf("серва %d была в режиме вращения, вернула в режим позиции\n", id);
}

bool scsPing(uint8_t id) {
    scsSend(id, kScsPing, nullptr, 0);
    return scsReply(id, nullptr, 0) == 0;
}

void goalRaw(uint8_t id, int raw, uint16_t ms) {
    const uint8_t data[6] = {static_cast<uint8_t>(raw >> 8), static_cast<uint8_t>(raw), static_cast<uint8_t>(ms >> 8),
                             static_cast<uint8_t>(ms), 0, 0};
    scsWrite(id, kScsGoal, data, sizeof(data));
}

void goal(Axis& a, int16_t tenths, uint16_t ms) {
    if (tenths < a.lo) tenths = a.lo;
    if (tenths > a.hi) tenths = a.hi;
    int raw = a.zero + tenths * 16 / 50;
    if (raw < 0) raw = 0;
    if (raw > sima::kServoRawMax) raw = sima::kServoRawMax;
    uint32_t now = millis();
    raw = a.guard.clamp(raw, now);
    a.goal = raw;
    a.guard.aim(raw, ms, now);
    goalRaw(a.id, raw, ms);
}

bool feedback(uint8_t id, sima::ServoSample& out) {
    uint8_t params[2] = {kScsPosition, static_cast<uint8_t>(sima::kServoFeedbackLen)};
    scsSend(id, kScsRead, params, 2);
    uint8_t mem[sima::kServoFeedbackLen];
    if (scsReply(id, mem, sizeof(mem)) != static_cast<int>(sizeof(mem))) return false;
    return sima::decodeServoFeedback(mem, out);
}

void trace(Axis& a, const sima::ServoSample& sample, uint32_t nowMs) {
    if (sample.load > a.peakLoad) a.peakLoad = sample.load;
    if (sample.current > a.peakCurrent) a.peakCurrent = sample.current;
    if (nowMs - a.traceMs < kTraceEveryMs) return;
    a.traceMs = nowMs;
    bool same = sample.pos == a.traced.pos && sample.load == a.traced.load && sample.current == a.traced.current;
    if (same && a.peakLoad == sample.load && a.peakCurrent == sample.current) return;
    a.traced = sample;
    Serial.printf("серва %d: положение %d, цель %d, нагрузка %d (пик %d), ток %d (пик %d)\n", a.id, sample.pos, a.goal,
                  sample.load, a.peakLoad, sample.current, a.peakCurrent);
    a.peakLoad = 0;
    a.peakCurrent = 0;
}

bool findServos() {
    bool ping1 = scsPing(cfg::kYawId);
    heardYaw = heard;
    bool ping2 = scsPing(cfg::kPitchId);
    heardPitch = heard;
    yaw.present = ping1;
    pitch.present = ping2;
    servos = ping1 || ping2;
    if (ping1) positionMode(cfg::kYawId);
    if (ping2) positionMode(cfg::kPitchId);
    return servos;
}

/// Сервы без шины 5 В не проснутся: если она выключена, её включают снова. Только в первой попытке: без батареи M5Unified отменяет включение, проверяя его до секунды.
void wakeBus() {
    if (M5.Power.getExtOutput()) return;
    M5.Power.setExtOutput(true);
    Serial.printf("тело: шина 5 В была выключена, включаю: %d\n", M5.Power.getExtOutput());
}

const uint32_t kRestartAfter = 2;

/// После холодного включения сервы молчат, сколько ни снимай с них питание, а после сброса ESP32 отвечают сразу. Перезапуск один: если и после него молчат, их просто нет.
void restartForServos() {
    silentMark = kSilentMagic;
    silentHeard[0] = heardYaw;
    silentHeard[1] = heardPitch;
    Serial.println("тело: сервы молчат после включения, перезапускаю");
    Serial.flush();
    esp_restart();
}

void searchServos(uint32_t nowMs) {
    switch (search.tick(nowMs)) {
        case sima::ServoSearch::Step::PowerOff:
            if (search.attempts() == 0) wakeBus();
            if (!expander) {
                expander = startExpander(1);
                if (expander) paint(0, 0, 0);
            }
            if (expander) expanderBit(kRegGpioOut, cfg::kServoPowerPin, false);
            break;
        case sima::ServoSearch::Step::PowerOn:
            if (expander) expanderBit(kRegGpioOut, cfg::kServoPowerPin, true);
            break;
        case sima::ServoSearch::Step::Ping:
            search.result(findServos(), millis());
            if (servos) {
                appeared = true;
                Serial.printf("тело: сервы нашлись с попытки %u: %d/%d\n", static_cast<unsigned>(search.attempts()),
                              yaw.present, pitch.present);
            } else {
                Serial.printf("тело: сервы не ответили, попытка %u, шина 5 В %d, расширитель %d, в ответ %u/%u байт\n",
                              static_cast<unsigned>(search.attempts()), M5.Power.getExtOutput(), expander,
                              static_cast<unsigned>(heardYaw), static_cast<unsigned>(heardPitch));
                if (search.attempts() == kRestartAfter && esp_reset_reason() != ESP_RST_SW) restartForServos();
            }
            break;
        default:
            break;
    }
}

/// Серва, упёршаяся в ограничитель или в руку, гудит и греется: цель становится её положением. Опрашиваются только сервы, которые ответили на поиск, иначе каждый опрос молчащей стоил бы цикл ожидания ответа.
void watch(Axis& a, uint32_t nowMs) {
    if (!a.present || !a.guard.due(nowMs)) return;
    sima::ServoSample sample;
    if (!feedback(a.id, sample)) {
        a.guard.miss(nowMs);
        return;
    }
    trace(a, sample, nowMs);
    int hold;
    if (!a.guard.feed(sample, nowMs, hold)) return;
    goalRaw(a.id, hold, kHoldMs);
    Serial.printf("серва %d упёрлась на %d (ток %d, нагрузка %d), усилие снято\n", a.id, hold, sample.current, sample.load);
}

}  // namespace

bool begin() {
    if (started) return expander || servos;
    started = true;
    HeadZeros zeros = HeadZeros::load();
    yaw.zero = zeros.yaw;
    pitch.zero = zeros.pitch;
    expander = startExpander(6);
    if (expander) paint(0, 0, 0);
    Serial1.begin(cfg::kServoBaud, SERIAL_8N1, cfg::kServoRx, cfg::kServoTx);
    delay(sima::kServoWakeMs);
    findServos();
    search.start(servos, millis());
    Serial.printf("тело: шина 5 В %d, расширитель %d, сервы %d/%d, нули %d/%d\n", M5.Power.getExtOutput(), expander,
                  yaw.present, pitch.present, yaw.zero, pitch.zero);
    if (esp_reset_reason() == ESP_RST_SW && silentMark == kSilentMagic) {
        Serial.printf("тело: до перезапуска сервы молчали, в ответ %u/%u байт\n", static_cast<unsigned>(silentHeard[0]),
                      static_cast<unsigned>(silentHeard[1]));
    }
    silentMark = 0;
    return expander || servos;
}

void pose(const sima::HeadPose& p) {
    if (yaw.present) goal(yaw, p.yaw, p.ms);
    if (pitch.present) goal(pitch, p.pitch, p.ms);
}

void torque(bool on) {
    if (!servos) return;
    const uint8_t value = on ? 1 : 0;
    scsWrite(cfg::kYawId, kScsTorque, &value, 1);
    scsWrite(cfg::kPitchId, kScsTorque, &value, 1);
    if (!on) {
        yaw.guard.reset();
        pitch.guard.reset();
    }
}

bool hasServos() {
    return servos;
}

bool servosAppeared() {
    bool was = appeared;
    appeared = false;
    return was;
}

Zero zeroHere() {
    if (!servos) return Zero::NoAnswer;
    int turn = yaw.present ? scsReadWord(cfg::kYawId, kScsPosition) : -1;
    int tilt = pitch.present ? scsReadWord(cfg::kPitchId, kScsPosition) : -1;
    if (turn < 0 && tilt < 0) return Zero::NoAnswer;
    bool turnOk = turn < 0 || sima::validServoZero(turn, yaw.factory);
    bool tiltOk = tilt < 0 || sima::validServoZero(tilt, pitch.factory);
    if (!turnOk || !tiltOk) {
        Serial.printf("нули серв не записаны: %d/%d далеко от заводских %d/%d\n", turn, tilt, yaw.factory, pitch.factory);
        return Zero::TooFar;
    }
    HeadZeros zeros = HeadZeros::load();
    if (turn >= 0) zeros.yaw = turn;
    if (tilt >= 0) zeros.pitch = tilt;
    zeros.save();
    yaw.zero = zeros.yaw;
    pitch.zero = zeros.pitch;
    yaw.guard.reset();
    pitch.guard.reset();
    Serial.printf("нули серв записаны: %d/%d\n", zeros.yaw, zeros.pitch);
    return Zero::Saved;
}

void zeroReset() {
    HeadZeros::forget();
    HeadZeros zeros;
    yaw.zero = zeros.yaw;
    pitch.zero = zeros.pitch;
    yaw.guard.reset();
    pitch.guard.reset();
}

bool servoPower(bool on) {
    if (!expander) return false;
    expanderBit(kRegGpioOut, cfg::kServoPowerPin, on);
    return true;
}

void light(const sima::Rgb& c, bool breath, uint32_t forMs, uint32_t nowMs) {
    color = c;
    breathing = breath;
    lightUntil = forMs ? nowMs + forMs : 0;
    lastLightMs = 0;
    paint(c.r, c.g, c.b);
}

void tick(uint32_t nowMs) {
    searchServos(nowMs);
    watch(yaw, nowMs);
    watch(pitch, nowMs);
    if (!expander || nowMs - lastLightMs < 80) return;
    lastLightMs = nowMs;
    if (lightUntil && static_cast<int32_t>(nowMs - lightUntil) >= 0) {
        lightUntil = 0;
        color = {};
        breathing = false;
        paint(0, 0, 0);
        return;
    }
    if (!breathing) return;
    float k = 0.55f + 0.45f * sinf(static_cast<float>(nowMs % 4000) / 4000.0f * 2 * PI);
    paint(static_cast<uint8_t>(color.r * k), static_cast<uint8_t>(color.g * k), static_cast<uint8_t>(color.b * k));
}

}  // namespace body
