// Бейдж непрочитанного на лице: что написать и где нарисовать при любом положении тела.
#pragma once

#include <cstdint>
#include <string>

#include "motion.h"

namespace sima {

/// Выше этого бейдж пишет «9+».
constexpr uint32_t kBadgeDigits = 9;
constexpr uint8_t kBadgeMore = kBadgeDigits + 1;

/// Что бейдж показывает: 0 - ничего, 1..9 - число, `kBadgeMore` - «9+». Погашенный экран (`screenLevel` 0) бейдж не будит и не рисуется на нём, даже когда надпись его подсвечивает.
uint8_t badgeShown(uint32_t count, uint8_t screenLevel);

std::string badgeLabel(uint8_t shown);

/// Середина бейджа на экране и угол его надписи.
struct BadgeSpot {
    float x = 0, y = 0, angle = 0;
};

/// Правый верхний угол кадра так, как его видит читающий: кадр `width` x `height` повёрнут по `turn`.
BadgeSpot badgeSpot(TextTurn turn, int width, int height, int radius, int margin);

}  // namespace sima
