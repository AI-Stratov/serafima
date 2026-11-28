// Касания тела: тычок и коса на экране, поглаживание по сенсору на макушке.
#pragma once

#include <cstdint>

#include "events.h"

namespace sima {

/// Касание экрана 320x240 в точке начала: коса - справа внизу, у плеча Симы, остальное - тычок. Провели пальцем не по косе - погладили.
Touch screenTouch(int x, int y, bool swiped);

/// Сенсор Si12T на макушке: три зоны силой 0-3 в одном байте. Палец, проехавший по зонам дальше порога, - погладили; одно касание - одно поглаживание.
class HeadStroke {
public:
    bool feed(uint8_t zones);

private:
    bool touched_ = false;
    bool counted_ = false;
    int from_ = 0;
};

}  // namespace sima
