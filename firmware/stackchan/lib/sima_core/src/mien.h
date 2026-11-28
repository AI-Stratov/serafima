// Лицо во времени: рисунок позы, короткие реакции поверх него, моргание, взгляд на владельца и рот.
#pragma once

#include <cstdint>

#include "behavior.h"

namespace sima {

/// Что нарисовать сейчас: поза и вставки поверх неё. Вставки, которых у позы нет в кадрах, экран пропускает.
struct Frame {
    Face face = Face::Hunger1;
    bool blink = false;
    bool mouth = false;
    bool front = false;

    bool operator==(const Frame& o) const {
        return face == o.face && blink == o.blink && mouth == o.mouth && front == o.front;
    }
    bool operator!=(const Frame& o) const { return !(*this == o); }
};

class Mien {
public:
    void settle(Face face, bool lively, uint32_t nowMs);
    /// Короткая реакция поверх позы. Слушать владельца замершее лицо не станет, и голос она не перебивает.
    void react(Face face, uint32_t ms, uint32_t nowMs, bool look = false);
    /// Идёт реакция: даже погашенный экран на это время светится.
    bool reacting(uint32_t nowMs) const;
    /// Рот двигается столько, сколько длилась бы реплика вслух; сам текст телу не приходит.
    void talk(uint32_t chars, uint32_t nowMs);
    /// Звучит голос: поза разговора и рот поверх любой позы, даже замершей, пока идёт звук.
    void speak(uint32_t ms, uint32_t nowMs);
    /// Голос оборван раньше срока: лицо больше не говорит и может слушать.
    void hush();
    Frame at(uint32_t nowMs);
    /// true один раз, когда короткая реакция кончилась и голове пора вернуться к жесту состояния.
    bool reactionOver(uint32_t nowMs);

private:
    uint32_t random(uint32_t from, uint32_t to);

    Face face_ = Face::Hunger1;
    bool lively_ = true;
    Face reaction_ = Face::Hunger1;
    uint32_t reactionUntil_ = 0;
    bool reacting_ = false;
    bool reactionLook_ = false;
    uint32_t talkFrom_ = 0;
    uint32_t talkUntil_ = 0;
    bool speaking_ = false;
    uint32_t speakUntil_ = 0;
    uint32_t blinkAt_ = 0;
    uint32_t glanceAt_ = 0;
    bool started_ = false;
    uint32_t seed_ = 0x51A;
};

}  // namespace sima
