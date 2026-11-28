// Тело A180: сервы головы SCS0009 и светодиоды через расширитель PY32.
#pragma once

#include <Arduino.h>

#include "behavior.h"
#include "gestures.h"

namespace body {

/// false - тело не ответило: прошивка работает одним лицом.
bool begin();
void pose(const sima::HeadPose& p);
void torque(bool on);
enum class Zero { Saved, NoAnswer, TooFar };
/// true - хотя бы одна серва нашлась, при старте или поиском после него.
bool hasServos();
/// true один раз, когда сервы, молчавшие при старте, нашлись: голове пора занять позу.
bool servosAppeared();
/// Записывает нынешнее положение голов как нули серв (голову предварительно отпустили и поставили рукой); дальше от заводского, чем окно, не записывается.
Zero zeroHere();
/// Возвращает нули по умолчанию.
void zeroReset();
/// Питание серв целиком, для проверки писка; false - расширитель тела не ответил.
bool servoPower(bool on);
void light(const sima::Rgb& color, bool breath, uint32_t forMs, uint32_t nowMs);
void tick(uint32_t nowMs);

}  // namespace body
