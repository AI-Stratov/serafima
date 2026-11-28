// Счёт времени на батарее.
#include "battery.h"

namespace sima {

namespace {

const uint32_t kSaveEveryMinutes = 5;
/// Дольше этого между замерами - значит, тело не работало (перезагрузка, сон), и время не считается.
const uint32_t kGapMs = 5 * 60 * 1000;
/// Кабель, воткнутый на секунду или задетый на ходу, разряд не обрывает: USB должен продержаться столько.
const uint32_t kUsbConfirmMs = 30 * 1000;

}  // namespace

bool BatteryClock::feed(uint32_t nowMs, int usbMv, int level, int millivolts) {
    uint32_t elapsed = seen_ ? nowMs - lastMs_ : 0;
    lastMs_ = nowMs;
    seen_ = true;
    if (elapsed > kGapMs) elapsed = 0;
    if (level < 0) level = 0;
    if (level > 100) level = 100;

    if (usbMv >= kUsbPresentMv) {
        if (!usbSeen_) {
            usbSeen_ = true;
            usbSinceMs_ = nowMs;
        }
        if (nowMs - usbSinceMs_ < kUsbConfirmMs) return false;
        bool ended = run_.started();
        if (ended) finished_ = run_;
        run_ = BatteryRun();
        carryMs_ = 0;
        savedMinutes_ = 0;
        return ended;
    }

    usbSeen_ = false;
    bool first = !run_.started();
    if (first) run_.from = static_cast<int8_t>(level);
    run_.level = static_cast<int8_t>(level);
    run_.millivolts = static_cast<uint16_t>(millivolts < 0 ? 0 : millivolts);
    carryMs_ += elapsed;
    run_.minutes += carryMs_ / 60000;
    carryMs_ %= 60000;
    bool due = first || run_.minutes >= savedMinutes_ + kSaveEveryMinutes;
    if (due) savedMinutes_ = run_.minutes;
    return due;
}

}  // namespace sima
