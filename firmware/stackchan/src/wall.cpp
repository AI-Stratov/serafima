// Настенные часы тела на BM8563.
#include "wall.h"

#include <M5Unified.h>

#include "bedtime.h"

namespace {

const uint32_t kSyncDriftS = 2;
uint32_t anchorEpoch = 0;
uint32_t anchorMs = 0;

}  // namespace

namespace wall {

uint32_t epoch() {
    if (M5.Rtc.isEnabled()) {
        m5::rtc_datetime_t dt;
        if (M5.Rtc.getVoltLow() || !M5.Rtc.getDateTime(&dt)) return 0;
        return sima::epochOf({dt.date.year, dt.date.month, dt.date.date, dt.time.hours, dt.time.minutes, dt.time.seconds});
    }
    if (anchorEpoch == 0) return 0;
    return anchorEpoch + (millis() - anchorMs) / 1000;
}

void sync(uint32_t serverNow) {
    if (serverNow == 0) return;
    anchorEpoch = serverNow;
    anchorMs = millis();
    if (!M5.Rtc.isEnabled()) return;
    uint32_t mine = epoch();
    uint32_t drift = mine > serverNow ? mine - serverNow : serverNow - mine;
    if (mine != 0 && drift <= kSyncDriftS) return;
    sima::Civil c = sima::civilOf(serverNow);
    tm t{};
    t.tm_year = c.year - 1900;
    t.tm_mon = c.month - 1;
    t.tm_mday = c.day;
    t.tm_hour = c.hour;
    t.tm_min = c.minute;
    t.tm_sec = c.second;
    M5.Rtc.setDateTime(&t);
    Serial.printf("часы тела: было %u, стало %u\n", static_cast<unsigned>(mine), static_cast<unsigned>(serverNow));
}

}  // namespace wall
