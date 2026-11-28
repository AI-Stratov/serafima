// Распознавание касаний.
#include "touch.h"

namespace sima {

namespace {

/// Коса в кадре робота: x 216-254, y от 171 до низа экрана; с запасом под наклон головы и толщину пальца.
const int kBraidLeft = 206;
const int kBraidRight = 266;
const int kBraidTop = 160;
/// Сдвиг центра касания по зонам, как у M5Stack: от -100 до 100.
const int kStroke = 40;

}  // namespace

Touch screenTouch(int x, int y, bool swiped) {
    if (x >= kBraidLeft && x <= kBraidRight && y >= kBraidTop) return Touch::Braid;
    return swiped ? Touch::Pet : Touch::Poke;
}

bool HeadStroke::feed(uint8_t zones) {
    int a = zones & 3, b = (zones >> 2) & 3, c = (zones >> 4) & 3;
    int total = a + b + c;
    if (!total) {
        touched_ = counted_ = false;
        return false;
    }
    int at = (c - a) * 100 / total;
    if (!touched_) {
        touched_ = true;
        from_ = at;
        return false;
    }
    if (counted_ || (at - from_ < kStroke && from_ - at < kStroke)) return false;
    counted_ = true;
    return true;
}

}  // namespace sima
