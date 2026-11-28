// Радар присутствия.
#include "sense.h"

#include "config.h"

namespace sense {

namespace {

sima::PresenceFilter filter(cfg::kAwayAfterMs, cfg::kTouchHereMs);
#if SIMA_RADAR == 1
sima::Ld2410Parser parser;
const uint32_t kBaud = 256000;
#elif SIMA_RADAR == 2
sima::Mr24Parser parser;
const uint32_t kBaud = 115200;
#endif

}  // namespace

void begin() {
#if SIMA_RADAR
    Serial2.begin(kBaud, SERIAL_8N1, cfg::kRadarRx, cfg::kRadarTx);
#endif
}

void tick(uint32_t nowMs) {
#if SIMA_RADAR
    while (Serial2.available()) {
        if (parser.feed(static_cast<uint8_t>(Serial2.read()))) filter.seen(parser.target(), nowMs);
    }
#else
    (void)nowMs;
#endif
}

void touched(uint32_t nowMs) {
    filter.touched(nowMs);
}

sima::Presence presence(uint32_t nowMs) {
    return filter.state(nowMs);
}

}  // namespace sense
