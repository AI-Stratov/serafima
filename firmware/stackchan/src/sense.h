// Радар присутствия на Grove: есть ли кто-то перед телом.
#pragma once

#include <Arduino.h>

#include "radar.h"

namespace sense {

/// Без радара (`SIMA_RADAR` 0) присутствие всегда неизвестно, и тело ведёт себя как при владельце рядом.
void begin();
void tick(uint32_t nowMs);
void touched(uint32_t nowMs);
sima::Presence presence(uint32_t nowMs);

}  // namespace sense
