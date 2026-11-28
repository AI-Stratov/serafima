// Питание тела: заряд, зарядка от USB, время жизни без провода.
#include "power.h"

#include <M5Unified.h>

#include "battery.h"
#include "settings.h"

namespace power {

namespace {

const uint32_t kEveryMs = 60000;
/// Выше этого заряда отсутствие зарядки при USB не тревожит: батарея полна или почти полна.
const int kFullLevel = 95;
const uint8_t kPmicAddr = 0x34;
const uint8_t kRegInputLimit = 0x16;
const uint8_t kRegChargeCurrent = 0x62;
const uint32_t kPmicHz = 400000;
/// Ток заряда AXP2101 в мА по значению регистра 0x62 (ступени из даташита и заводской прошивки StackChan).
const int kChargeMa[] = {0, 25, 50, 75, 100, 125, 150, 175, 200, 300, 400, 500, 600, 700, 800, 900, 1000};

sima::BatteryRun stored;
sima::BatteryClock clock_{stored};
uint32_t lastMs = 0;

struct Reading {
    int level;
    int millivolts;
    int usbMv;
    bool charging;
};

Reading read() {
    Reading r;
    r.level = M5.Power.getBatteryLevel();
    r.millivolts = M5.Power.getBatteryVoltage();
    r.usbMv = M5.Power.getVBUSVoltage();
    r.charging = M5.Power.isCharging() == m5::Power_Class::is_charging;
    return r;
}

bool usb(const Reading& r) {
    return r.usbMv >= sima::kUsbPresentMv;
}

bool notCharging(const Reading& r) {
    return usb(r) && !r.charging && r.level < kFullLevel;
}

void report(const Reading& r) {
    const sima::BatteryRun& run = clock_.run();
    Serial.printf("питание: заряд %d%%, батарея %d мВ, USB %d мВ, зарядка %s", r.level, r.millivolts, r.usbMv,
                  r.charging ? "идёт" : "не идёт");
    if (run.started()) {
        Serial.printf(", на батарее %u мин (с %d%%)", static_cast<unsigned>(run.minutes), run.from);
    }
    const sima::BatteryRun& done = clock_.finished();
    if (done.started()) {
        Serial.printf(", прошлый разряд %u мин (%d%% -> %d%%)", static_cast<unsigned>(done.minutes), done.from, done.level);
    }
    if (notCharging(r)) Serial.print(", ВНИМАНИЕ: USB есть, а батарея не заряжается");
    Serial.println();
}

void feed(const Reading& r, uint32_t nowMs) {
    if (!clock_.feed(nowMs, r.usbMv < 0 ? 0 : r.usbMv, r.level, r.millivolts)) return;
    powerlog::save(clock_.run());
    if (!usb(r)) return;
    const sima::BatteryRun& done = clock_.finished();
    Serial.printf("разряд кончился подключением USB: прожило %u мин, заряд с %d%% до %d%% (%u мВ)\n",
                  static_cast<unsigned>(done.minutes), done.from, done.level, static_cast<unsigned>(done.millivolts));
}

}  // namespace

void begin() {
    stored = powerlog::load();
    clock_ = sima::BatteryClock(stored);
    Reading r = read();
    uint32_t now = millis();
    lastMs = now;
    feed(r, now);
    report(r);
    uint8_t current = M5.In_I2C.readRegister8(kPmicAddr, kRegChargeCurrent, kPmicHz) & 0x1F;
    uint8_t limit = M5.In_I2C.readRegister8(kPmicAddr, kRegInputLimit, kPmicHz);
    Serial.printf("питание: ток заряда %d мА (регистр 0x62 = %u), предел тока от USB: регистр 0x16 = 0x%02X\n",
                  current < sizeof(kChargeMa) / sizeof(kChargeMa[0]) ? kChargeMa[current] : -1, current, limit);
}

void tick(uint32_t nowMs) {
    if (nowMs - lastMs < kEveryMs) return;
    lastMs = nowMs;
    Reading r = read();
    feed(r, nowMs);
    report(r);
}

String status() {
    Reading r = read();
    String text = "Заряд " + String(r.level) + "%, батарея " + String(r.millivolts) + " мВ. ";
    text += usb(r) ? "USB подключён. " : "USB не подключён. ";
    text += r.charging ? "Зарядка идёт." : "Зарядка не идёт.";
    if (notCharging(r)) text += " Батарея не заряжается, хотя USB есть.";
    return text;
}

}  // namespace power
