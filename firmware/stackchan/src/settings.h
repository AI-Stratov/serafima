// Настройки тела в NVS: сеть Wi-Fi, ключ подключения к Симе, нули серв и память о разряде.
#pragma once

#include <Arduino.h>

#include "battery.h"
#include "bedtime.h"
#include "config.h"

struct Settings {
    String ssid;
    String password;
    String key;

    bool complete() const { return ssid.length() > 0 && key.length() > 0; }

    static Settings load();
    void save() const;
    static void forgetKey();
};

/// Нули серв хранятся под теми же ключами, что в заводской прошивке StackChan, поэтому калибровка, сделанная ею, подхватывается.
struct HeadZeros {
    int yaw = cfg::kYawZero;
    int pitch = cfg::kPitchZero;

    static HeadZeros load();
    void save() const;
    static void forget();
};

namespace bedtime {

/// Окна сна переживают перезагрузку: без связи и без новых окон тело ложится по прежним.
sima::SleepPlan load();
void save(const sima::SleepPlan& plan);

}  // namespace bedtime

namespace powerlog {

sima::BatteryRun load();
void save(const sima::BatteryRun& run);

}  // namespace powerlog
