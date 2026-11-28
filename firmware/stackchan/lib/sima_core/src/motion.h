// Положение и тряска тела по ускорению ИМУ.
#pragma once

#include <cstdint>

#include "events.h"

namespace sima {

/// Как тело лежит: стоит, перевёрнуто, упало вперёд, назад или на бок (экран влево или вправо от тела).
enum class Lie : uint8_t { Unknown, Upright, Upturned, Forward, Back, Left, Right };

/// На сколько повернуть строки текста на экране, чтобы читались прямо: по часовой стрелке на четверть, на пол-оборота, против на четверть.
enum class TextTurn : uint8_t { None, Cw90, Half, Ccw90 };

/// Угол в градусах по часовой стрелке, на который повёрнут текст.
float turnAngle(TextTurn turn);

/// Поворот текста по положению тела; `yUp` - ось y смотрит вверх, когда тело стоит. Ось z ИМУ смотрит на зрителя, поэтому при оси y вверх ось x смотрит вправо: тело на боку, где вверху ось x (Left), подняло правый край экрана, и текст надо повернуть по часовой. Упало на экран или на спину - текст не виден, поворота нет.
TextTurn textTurn(Lie lie, bool yUp);

/// Ускорение в g. Тряска - три резких скачка за секунду, как у M5Stack; положение - по направлению силы тяжести, как у сообщества stack-chan, и засчитывается, только продержавшись. Вверх - ось y, её знак запоминается по первому спокойному замеру, где тело стоит или перевёрнуто; включённое лёжа тело ждёт, пока его поставят.
class Motion {
public:
    /// true - случилось касание `out`.
    bool feed(float x, float y, float z, uint32_t nowMs, Touch& out);
    /// Свои сервы двигают голову и трясут корпус: замеры до следующего `feed` не сравниваются, начатая тряска забывается.
    void quiet();
    /// Как тело лежит, когда это продержалось: тот же срок, что у касаний положения, поэтому поворот на границе не мигает.
    Lie lie() const { return lie_; }
    TextTurn turn() const { return textTurn(lie_, up_ > 0); }

private:
    Lie lieOf(float x, float y, float z) const;

    bool havePrev_ = false;
    float px_ = 0, py_ = 0, pz_ = 0;
    int jolts_ = 0;
    uint32_t joltAt_ = 0;
    uint32_t firstJoltAt_ = 0;
    bool shook_ = false;
    uint32_t shookAt_ = 0;
    float up_ = 0;
    Lie lie_ = Lie::Unknown;
    Lie seen_ = Lie::Unknown;
    uint32_t seenSince_ = 0;
};

}  // namespace sima
