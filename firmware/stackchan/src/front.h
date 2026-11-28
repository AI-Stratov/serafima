// Датчик LTR-553 на передней панели CoreS3: свет в комнате и рука у лица.
#pragma once

#include <Arduino.h>

#include "events.h"

namespace front {

struct Sensed {
    bool near = false;
    /// Новый уровень света, если он сменился; иначе `Unknown`.
    sima::Room room = sima::Room::Unknown;
};

/// Без датчика тело живёт как раньше: свет в комнате серверу неизвестен, рука не замечается.
bool begin();
Sensed tick(uint32_t nowMs);

}  // namespace front
