// Хранение настроек тела.
#include "settings.h"

#include <Preferences.h>

#include "servo.h"

namespace {
const char kSpace[] = "sima";
}

Settings Settings::load() {
    Preferences p;
    Settings s;
    if (p.begin(kSpace, true)) {
        s.ssid = p.getString("ssid", "");
        s.password = p.getString("pass", "");
        s.key = p.getString("key", "");
        p.end();
    }
    return s;
}

void Settings::save() const {
    Preferences p;
    if (!p.begin(kSpace, false)) return;
    p.putString("ssid", ssid);
    p.putString("pass", password);
    p.putString("key", key);
    p.end();
}

void Settings::forgetKey() {
    Preferences p;
    if (!p.begin(kSpace, false)) return;
    p.remove("key");
    p.end();
}

namespace {
const char kServoSpace[] = "servo";
const char kYawKey[] = "zero_pos_1";
const char kPitchKey[] = "zero_pos_2";
const char kPowerSpace[] = "power";
const char kBedSpace[] = "bed";
}  // namespace

HeadZeros HeadZeros::load() {
    Preferences p;
    HeadZeros z;
    if (!p.begin(kServoSpace, true)) return z;
    int yaw = p.getInt(kYawKey, -1);
    int pitch = p.getInt(kPitchKey, -1);
    p.end();
    if (sima::validServoZero(yaw, cfg::kYawZero)) z.yaw = yaw;
    if (sima::validServoZero(pitch, cfg::kPitchZero)) z.pitch = pitch;
    return z;
}

void HeadZeros::save() const {
    Preferences p;
    if (!p.begin(kServoSpace, false)) return;
    p.putInt(kYawKey, yaw);
    p.putInt(kPitchKey, pitch);
    p.end();
}

void HeadZeros::forget() {
    Preferences p;
    if (!p.begin(kServoSpace, false)) return;
    p.remove(kYawKey);
    p.remove(kPitchKey);
    p.end();
}

namespace bedtime {

sima::SleepPlan load() {
    Preferences p;
    sima::SleepPlan plan;
    if (!p.begin(kBedSpace, true)) return plan;
    size_t bytes = p.getBytesLength("windows");
    if (bytes > 0 && bytes % sizeof(sima::Window) == 0 && bytes <= sizeof(plan.windows)) {
        p.getBytes("windows", plan.windows, bytes);
        plan.count = static_cast<uint8_t>(bytes / sizeof(sima::Window));
    }
    p.end();
    return plan;
}

void save(const sima::SleepPlan& plan) {
    Preferences p;
    if (!p.begin(kBedSpace, false)) return;
    if (plan.count == 0) {
        p.remove("windows");
    } else {
        p.putBytes("windows", plan.windows, plan.count * sizeof(sima::Window));
    }
    p.end();
}

}  // namespace bedtime

namespace powerlog {

sima::BatteryRun load() {
    Preferences p;
    sima::BatteryRun run;
    if (!p.begin(kPowerSpace, true)) return run;
    run.minutes = p.getUInt("minutes", 0);
    run.from = static_cast<int8_t>(p.getChar("from", -1));
    run.level = static_cast<int8_t>(p.getChar("level", -1));
    run.millivolts = p.getUShort("mv", 0);
    p.end();
    return run;
}

void save(const sima::BatteryRun& run) {
    Preferences p;
    if (!p.begin(kPowerSpace, false)) return;
    p.putUInt("minutes", run.minutes);
    p.putChar("from", run.from);
    p.putChar("level", run.level);
    p.putUShort("mv", run.millivolts);
    p.end();
}

}  // namespace powerlog
