// LTR-553 на внутренней шине I2C: регистры по описанию датчика, усиление 48x, выдержка 100 мс.
#include "front.h"

#include <M5Unified.h>

#include "room.h"

namespace front {

namespace {

const uint8_t kAddr = 0x23;
const uint32_t kI2cHz = 400000;
const uint8_t kAlsContr = 0x80;
const uint8_t kPsContr = 0x81;
const uint8_t kAlsMeasRate = 0x85;
/// Выдержка 100 мс и замер каждые 100 мс: при старте свет меряется быстро, пока экран погашен и включён.
const uint8_t kAlsEvery100Ms = 0x01;
const uint32_t kSettleMs = 250;
const uint8_t kPartId = 0x86;
const uint8_t kAlsData = 0x88;
const uint8_t kPsData = 0x8D;
/// Активный режим и усиление 48x (биты 4:2 ALS_CONTR = 110): до 1,3 тыс. лк, в тёмной комнате различимы доли люкса.
const uint8_t kAlsActive = 0x19;
const uint8_t kAlsGain = 48;
/// Пока замер при старте не сошёлся, он повторяется: экран при этом мигает на секунду.
const uint32_t kRecalibrateMs = 60000;
const int kCalibrateTries = 5;
/// Активный режим и индикатор насыщения (бит 5 PS_CONTR): засвеченный замер помечается битом 7 PS_DATA_1.
const uint8_t kPsActive = 0x23;
const uint32_t kPsEveryMs = 100;
const uint32_t kAlsEveryMs = 1000;
const uint32_t kReportEveryMs = 60000;

bool present = false;
uint32_t psMs = 0;
uint32_t alsMs = 0;
uint32_t reportMs = 0;
float lux = 0;
sima::ScreenGlow glow;
bool calibrated = false;
int tries = 0;
uint32_t calibratedMs = 0;
uint8_t litLevel = 0;
float litLux = 0;
uint32_t litMs = 0;
uint8_t shownLevel = 0;
uint32_t shownSince = 0;
uint16_t ps = 0;
sima::RoomLight room;
sima::HandNear hand;

bool readLux(float& out) {
    uint8_t d[4];
    if (!M5.In_I2C.readRegister(kAddr, kAlsData, d, sizeof(d), kI2cHz)) return false;
    out = sima::luxOf(static_cast<uint16_t>(d[3] << 8 | d[2]), static_cast<uint16_t>(d[1] << 8 | d[0]), kAlsGain);
    return true;
}

bool measureAt(uint8_t level, float& out) {
    M5.Display.setBrightness(level);
    delay(kSettleMs);
    return readLux(out);
}

/// Свет своего экрана на каждой ступени: без экрана, на ступенях и снова без экрана.
void calibrate(uint32_t nowMs) {
    uint8_t was = M5.Display.getBrightness();
    float before = 0, after = 0, lit[4] = {};
    bool ok = measureAt(0, before);
    for (size_t i = 0; i < 4; ++i) ok = ok && measureAt(sima::ScreenGlow::kLevels[i], lit[i]);
    ok = ok && measureAt(0, after);
    M5.Display.setBrightness(was);
    ++tries;
    calibratedMs = nowMs;
    calibrated = ok && glow.calibrate(before, lit, after);
    Serial.printf("датчик: без экрана %.1f и %.1f лк, ступени %.1f %.1f %.1f %.1f лк - %s\n", before, after, lit[0], lit[1], lit[2],
                  lit[3], calibrated ? "принято" : "свет менялся, повторю");
}

/// Экран сам погас со ступени, которую тело ставит: разница замеров до и после - свет этой ступени.
void noticeDimming(uint8_t level, float measured, uint32_t nowMs) {
    if (level == 0 && litLevel > 0 && nowMs - litMs <= 2 * kAlsEveryMs + kSettleMs) {
        glow.dimmed(litLevel, litLux, measured);
        Serial.printf("датчик: экран погас со ступени %u, его свет %.1f лк\n", litLevel, litLux - measured);
    }
    litLevel = level;
    litLux = measured;
    litMs = nowMs;
}

const char* name(sima::Room r) {
    switch (r) {
        case sima::Room::Dark: return "темно";
        case sima::Room::Dusk: return "полумрак";
        case sima::Room::Bright: return "светло";
        default: return "неизвестно";
    }
}

}  // namespace

bool begin() {
    present = M5.In_I2C.scanID(kAddr, kI2cHz) && (M5.In_I2C.readRegister8(kAddr, kPartId, kI2cHz) >> 4) == 0x9;
    if (present) {
        present = M5.In_I2C.writeRegister8(kAddr, kAlsMeasRate, kAlsEvery100Ms, kI2cHz) &&
                  M5.In_I2C.writeRegister8(kAddr, kAlsContr, kAlsActive, kI2cHz) &&
                  M5.In_I2C.writeRegister8(kAddr, kPsContr, kPsActive, kI2cHz);
    }
    if (present) calibrate(millis());
    Serial.printf("датчик света и близости %s\n", present ? "есть" : "не ответил");
    return present;
}

Sensed tick(uint32_t nowMs) {
    Sensed out;
    if (!present) return out;
    uint8_t level = M5.Display.getBrightness();
    if (level != shownLevel) {
        shownLevel = level;
        shownSince = nowMs;
    }
    if (nowMs - psMs >= kPsEveryMs) {
        psMs = nowMs;
        uint8_t d[2];
        if (M5.In_I2C.readRegister(kAddr, kPsData, d, sizeof(d), kI2cHz)) {
            ps = static_cast<uint16_t>((d[1] & 0x07) << 8 | d[0]);
            out.near = hand.feed(ps, d[1] & 0x80, nowMs);
            if (out.near) Serial.printf("датчик: рука у лица, отражение %u\n", ps);
        }
    }
    if (nowMs - alsMs >= kAlsEveryMs) {
        alsMs = nowMs;
        if (!calibrated && tries < kCalibrateTries && nowMs - calibratedMs >= kRecalibrateMs) calibrate(nowMs);
        float measured;
        if (nowMs - shownSince >= kSettleMs && readLux(measured)) {
            noticeDimming(shownLevel, measured, nowMs);
            lux = glow.room(measured, shownLevel);
            if (room.feed(lux, nowMs)) {
                out.room = room.level();
                Serial.printf("датчик: в комнате %s, %.1f лк\n", name(out.room), lux);
            }
        }
    }
    if (nowMs - reportMs >= kReportEveryMs) {
        reportMs = nowMs;
        Serial.printf("датчик: %.1f лк (%s), отражение %u\n", lux, name(room.level()), ps);
    }
    return out;
}

}  // namespace front
