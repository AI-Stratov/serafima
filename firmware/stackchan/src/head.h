// Сенсор касания на макушке корпуса: поглаживание.
#pragma once

#include <Arduino.h>

namespace head {

/// false - сенсора нет: гладить можно только по экрану.
bool begin();
/// true один раз на поглаживание.
bool stroked(uint32_t nowMs);

}  // namespace head
