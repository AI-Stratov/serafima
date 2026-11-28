// Свет в комнате и рука у лица.
#include "room.h"

#include <cstddef>

namespace sima {

namespace {

/// Пороги в люксах подбираются на железе: датчик за стеклом видит меньше, чем в комнате.
const float kDarkBelow = 3.0f;
const float kDarkLeaveAbove = 8.0f;
const float kBrightAbove = 60.0f;
const float kBrightLeaveBelow = 35.0f;
const uint32_t kLevelHoldMs = 10000;

const uint16_t kNearRise = 200;
const uint32_t kNearHoldMs = 150;
const uint32_t kArmAfterMs = 1500;
const uint32_t kNearEveryMs = 10000;

Room levelOf(float lux, Room was) {
    if (lux < kDarkBelow || (was == Room::Dark && lux <= kDarkLeaveAbove)) return Room::Dark;
    if (lux > kBrightAbove || (was == Room::Bright && lux >= kBrightLeaveBelow)) return Room::Bright;
    return Room::Dusk;
}

}  // namespace

float luxOf(uint16_t ch0, uint16_t ch1, uint8_t gain) {
    if (ch0 == 0xFFFF || ch1 == 0xFFFF) return 64000.0f / gain;
    float sum = static_cast<float>(ch0) + ch1;
    if (sum <= 0) return 0;
    float ratio = ch1 / sum;
    float lux = 0;
    if (ratio < 0.45f) {
        lux = 1.7743f * ch0 + 1.1059f * ch1;
    } else if (ratio < 0.64f) {
        lux = 4.2785f * ch0 - 1.9548f * ch1;
    } else if (ratio < 0.85f) {
        lux = 0.5926f * ch0 + 0.1185f * ch1;
    }
    return lux < 0 ? 0 : lux / gain;
}

namespace {

float clampGlow(float glow) {
    return glow < 0 ? 0 : glow > ScreenGlow::kGlowMax ? ScreenGlow::kGlowMax : glow;
}

}  // namespace

bool ScreenGlow::calibrate(float darkBefore, const float (&lit)[4], float darkAfter) {
    float drift = darkAfter - darkBefore;
    float bigger = darkAfter > darkBefore ? darkAfter : darkBefore;
    if (drift < 0) drift = -drift;
    if (drift > 1.0f + 0.2f * bigger) return false;
    float dark = (darkBefore + darkAfter) / 2;
    for (size_t i = 0; i < 4; ++i) glow_[i] = clampGlow(lit[i] - dark);
    return true;
}

void ScreenGlow::dimmed(uint8_t from, float before, float after) {
    for (size_t i = 0; i < 4; ++i) {
        if (kLevels[i] == from) glow_[i] = clampGlow(before - after);
    }
}

float ScreenGlow::at(uint8_t level) const {
    if (level == 0) return 0;
    if (level <= kLevels[0]) return glow_[0] * level / kLevels[0];
    for (size_t i = 1; i < 4; ++i) {
        if (level <= kLevels[i]) {
            float t = static_cast<float>(level - kLevels[i - 1]) / (kLevels[i] - kLevels[i - 1]);
            return glow_[i - 1] + (glow_[i] - glow_[i - 1]) * t;
        }
    }
    return glow_[3];
}

float ScreenGlow::room(float measured, uint8_t level) const {
    float lux = measured - at(level);
    return lux < 0 ? 0 : lux;
}

bool RoomLight::feed(float lux, uint32_t nowMs) {
    Room now = levelOf(lux, level_);
    if (level_ == Room::Unknown) {
        level_ = seen_ = now;
        return true;
    }
    if (now == level_) {
        seen_ = now;
        return false;
    }
    if (now != seen_) {
        seen_ = now;
        since_ = nowMs;
        return false;
    }
    if (nowMs - since_ < kLevelHoldMs) return false;
    level_ = now;
    return true;
}

bool HandNear::feed(uint16_t ps, bool saturated, uint32_t nowMs) {
    if (!started_) {
        started_ = true;
        floor_ = ps;
    }
    bool near = !saturated && ps >= floor_ + kNearRise;
    bool far = !saturated && ps < floor_ + kNearRise / 2;
    if (far) {
        if (!far_) farSince_ = nowMs;
        floor_ = ps < floor_ ? ps : floor_ + (ps - floor_) / 16;
        if (nowMs - farSince_ >= kArmAfterMs) armed_ = true;
    }
    if (near && !near_) nearSince_ = nowMs;
    far_ = far;
    near_ = near;
    if (!near || !armed_ || nowMs - nearSince_ < kNearHoldMs) return false;
    if (fired_ && nowMs - firedAt_ < kNearEveryMs) return false;
    armed_ = false;
    fired_ = true;
    firedAt_ = nowMs;
    return true;
}

}  // namespace sima
