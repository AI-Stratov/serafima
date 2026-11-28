// Сколько тело живёт без провода: счёт от последней зарядки, который переживает перезагрузку.
#pragma once

#include <cstdint>

namespace sima {

/// Питание считается внешним, пока на шине USB выше этого напряжения.
constexpr int kUsbPresentMv = 4000;

/// Что тело помнит о разряде: минуты на батарее с последнего подключения к USB, заряд в начале и в последнем замере.
struct BatteryRun {
    uint32_t minutes = 0;
    int8_t from = -1;
    int8_t level = -1;
    uint16_t millivolts = 0;

    bool started() const { return from >= 0; }
};

/// Считает разряд по замерам. Минуты копятся только пока USB нет; кабель, продержавшийся полминуты, обнуляет счёт, а то, что накопилось, остаётся в `finished()` для отчёта.
class BatteryClock {
public:
    explicit BatteryClock(const BatteryRun& saved) : run_(saved), savedMinutes_(saved.minutes) {}

    /// Замер раз в минуту или чаще. true - состояние изменилось настолько, что его стоит сохранить.
    bool feed(uint32_t nowMs, int usbMv, int level, int millivolts);
    const BatteryRun& run() const { return run_; }
    /// Разряд, который кончился подключением к USB; пуст, пока такого не было.
    const BatteryRun& finished() const { return finished_; }

private:
    BatteryRun run_;
    BatteryRun finished_;
    uint32_t lastMs_ = 0;
    bool seen_ = false;
    bool usbSeen_ = false;
    uint32_t usbSinceMs_ = 0;
    uint32_t carryMs_ = 0;
    uint32_t savedMinutes_;
};

}  // namespace sima
