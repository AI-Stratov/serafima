// Подпись и место бейджа непрочитанного.
#include "badge.h"

#include <cmath>

namespace sima {

uint8_t badgeShown(uint32_t count, uint8_t screenLevel) {
    if (count == 0 || screenLevel == 0) return 0;
    return count > kBadgeDigits ? kBadgeMore : static_cast<uint8_t>(count);
}

std::string badgeLabel(uint8_t shown) {
    if (shown == 0) return "";
    if (shown >= kBadgeMore) return "9+";
    return std::to_string(shown);
}

BadgeSpot badgeSpot(TextTurn turn, int width, int height, int radius, int margin) {
    bool sideways = turn == TextTurn::Cw90 || turn == TextTurn::Ccw90;
    float readW = static_cast<float>(sideways ? height : width);
    float readH = static_cast<float>(sideways ? width : height);
    float dx = readW / 2 - margin - radius;
    float dy = -(readH / 2 - margin - radius);
    float angle = turnAngle(turn);
    float rad = angle * 3.14159265f / 180.0f;
    BadgeSpot spot;
    spot.angle = angle;
    spot.x = width / 2.0f + dx * std::cos(rad) - dy * std::sin(rad);
    spot.y = height / 2.0f + dx * std::sin(rad) + dy * std::cos(rad);
    return spot;
}

}  // namespace sima
