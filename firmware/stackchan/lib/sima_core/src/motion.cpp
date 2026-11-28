// Тряска и положение.
#include "motion.h"

#include <cmath>

namespace sima {

namespace {

/// Сумма скачков по осям между замерами; у M5Stack 16 м/с².
const float kJolt = 1.6f;
const uint32_t kJoltGapMs = 100;
const uint32_t kJoltWindowMs = 1000;
const int kJolts = 3;
const uint32_t kShakeEveryMs = 3000;
const float kTilt = 0.75f;
/// Замер положения только в покое: тряска и толчки в него не идут.
const float kStill = 0.25f;
const uint32_t kLieHoldMs = 300;
const uint32_t kSettleHoldMs = 1000;

}  // namespace

float turnAngle(TextTurn turn) {
    switch (turn) {
        case TextTurn::Cw90: return 90.0f;
        case TextTurn::Half: return 180.0f;
        case TextTurn::Ccw90: return -90.0f;
        default: return 0.0f;
    }
}

TextTurn textTurn(Lie lie, bool yUp) {
    switch (lie) {
        case Lie::Upturned: return TextTurn::Half;
        case Lie::Left: return yUp ? TextTurn::Cw90 : TextTurn::Ccw90;
        case Lie::Right: return yUp ? TextTurn::Ccw90 : TextTurn::Cw90;
        default: return TextTurn::None;
    }
}

Lie Motion::lieOf(float x, float y, float z) const {
    float g = std::sqrt(x * x + y * y + z * z);
    if (g < 1 - kStill || g > 1 + kStill) return Lie::Unknown;
    float u = y / g * up_, sx = x / g, sz = z / g;
    if (u >= kTilt) return Lie::Upright;
    if (u <= -kTilt) return Lie::Upturned;
    if (std::fabs(sx) >= std::fabs(sz) && std::fabs(sx) >= kTilt) return sx >= 0 ? Lie::Left : Lie::Right;
    if (std::fabs(sz) >= kTilt) return sz < 0 ? Lie::Forward : Lie::Back;
    return Lie::Unknown;
}

void Motion::quiet() {
    havePrev_ = false;
    jolts_ = 0;
}

bool Motion::feed(float x, float y, float z, uint32_t nowMs, Touch& out) {
    if (up_ == 0) {
        float g = std::sqrt(x * x + y * y + z * z);
        if (g < 1 - kStill || g > 1 + kStill || std::fabs(y) / g < kTilt) return false;
        up_ = y < 0 ? -1.0f : 1.0f;
    }
    float jolt = havePrev_ ? std::fabs(x - px_) + std::fabs(y - py_) + std::fabs(z - pz_) : 0;
    px_ = x;
    py_ = y;
    pz_ = z;
    havePrev_ = true;
    if (jolt > kJolt && nowMs - joltAt_ >= kJoltGapMs) {
        if (jolts_ == 0 || nowMs - firstJoltAt_ >= kJoltWindowMs) {
            jolts_ = 1;
            firstJoltAt_ = nowMs;
        } else {
            ++jolts_;
        }
        joltAt_ = nowMs;
        if (jolts_ >= kJolts) {
            jolts_ = 0;
            if (!shook_ || nowMs - shookAt_ >= kShakeEveryMs) {
                shook_ = true;
                shookAt_ = nowMs;
                out = Touch::Shake;
                return true;
            }
        }
    }
    Lie now = lieOf(x, y, z);
    if (now == Lie::Unknown) return false;
    if (now != seen_) {
        seen_ = now;
        seenSince_ = nowMs;
    }
    if (now == lie_ || nowMs - seenSince_ < (now == Lie::Upright ? kSettleHoldMs : kLieHoldMs)) return false;
    Lie was = lie_;
    lie_ = now;
    switch (now) {
        case Lie::Upright:
            if (was == Lie::Unknown) return false;
            out = Touch::Settle;
            return true;
        case Lie::Upturned: out = Touch::Upturn; return true;
        case Lie::Forward: out = Touch::FallForward; return true;
        case Lie::Back: out = Touch::FallBack; return true;
        case Lie::Left: out = Touch::FallLeft; return true;
        case Lie::Right: out = Touch::FallRight; return true;
        default: return false;
    }
}

}  // namespace sima
