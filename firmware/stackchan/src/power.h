// Заряд, USB и время жизни на батарее.
#pragma once

#include <Arduino.h>

namespace power {

/// Пишет в журнал состояние питания и итог прошлого разряда, если он кончился подключением к USB.
void begin();
/// Раз в минуту строка в журнал и счёт времени на батарее; раз в пять минут запись в NVS.
void tick(uint32_t nowMs);
/// Строка для страницы настройки.
String status();

}  // namespace power
