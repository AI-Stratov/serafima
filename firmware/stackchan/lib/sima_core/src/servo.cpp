// Обратная связь серв и защита от упора.
#include "servo.h"

namespace sima {

namespace {

const uint32_t kSampleEveryMs = 50;
const int kArrivedRaw = 8;
const int kStuckRaw = 1;
const int kCurrentRise = 80;
const int kLoadRise = 150;
const int kCurrentSpike = 350;
const int kLoadSpike = 650;
const int kConfirmSamples = 2;
const int kMissesToGiveUp = 3;
const uint32_t kSettleMs = 150;
/// Упор в руку тоже упор, но руку рано или поздно уберут: граница живёт недолго и находится заново.
const uint32_t kLimitHoldMs = 60 * 1000;
const uint32_t kRepeatWithinMs = 30 * 1000;
const int kSameSpotRaw = 10;
const uint32_t kSearchEveryMs = 5000;
const uint32_t kPowerOffMs = 200;

int word(const uint8_t* mem, size_t at) {
    return (mem[at] << 8) | mem[at + 1];
}

int magnitude(int value, int signBit) {
    return value & ~(1 << signBit);
}

int absolute(int value) {
    return value < 0 ? -value : value;
}

bool alive(bool have, uint32_t untilMs, uint32_t nowMs) {
    return have && static_cast<int32_t>(nowMs - untilMs) < 0;
}

}  // namespace

bool decodeServoFeedback(const uint8_t* mem, ServoSample& out) {
    out.pos = word(mem, 0);
    out.load = magnitude(word(mem, 4), 10);
    out.current = magnitude(word(mem, 13), 15);
    return out.pos <= kServoRawMax;
}

bool validServoZero(int raw, int factory) {
    return raw >= 0 && raw <= kServoRawMax && absolute(raw - factory) <= kZeroWindow;
}

void StallGuard::forget() {
    havePrev_ = false;
    prevDirection_ = 0;
    confirmed_ = 0;
}

void StallGuard::aim(int targetRaw, uint16_t travelMs, uint32_t nowMs) {
    target_ = targetRaw;
    aimedMs_ = nowMs;
    travelMs_ = travelMs;
    active_ = true;
    misses_ = 0;
    forget();
}

void StallGuard::reset() {
    idle();
    lower_ = Side();
    upper_ = Side();
}

void StallGuard::idle() {
    active_ = false;
    forget();
}

bool StallGuard::due(uint32_t nowMs) const {
    return active_ && nowMs - sampledMs_ >= kSampleEveryMs;
}

void StallGuard::miss(uint32_t nowMs) {
    sampledMs_ = nowMs;
    forget();
    if (++misses_ >= kMissesToGiveUp) idle();
}

bool StallGuard::feed(const ServoSample& s, uint32_t nowMs, int& holdRaw) {
    sampledMs_ = nowMs;
    misses_ = 0;
    int delta = target_ - s.pos;
    if (absolute(delta) < kArrivedRaw) {
        idle();
        return false;
    }
    if (static_cast<int32_t>(nowMs - (aimedMs_ + travelMs_ + kSettleMs)) < 0) {
        forget();
        return false;
    }
    int direction = delta > 0 ? 1 : -1;
    if (havePrev_ && direction == prevDirection_) {
        int moved = absolute(s.pos - prevPos_);
        bool stuck = moved <= kStuckRaw;
        bool current = s.current >= kCurrentSpike || s.current - prevCurrent_ >= kCurrentRise;
        bool load = s.load >= kLoadSpike || s.load - prevLoad_ >= kLoadRise;
        if (stuck && (current || load)) {
            ++confirmed_;
        } else if (!stuck) {
            confirmed_ = 0;
        }
    } else {
        confirmed_ = 0;
    }
    havePrev_ = true;
    prevPos_ = s.pos;
    prevCurrent_ = s.current;
    prevLoad_ = s.load;
    prevDirection_ = direction;
    if (confirmed_ < kConfirmSamples) return false;

    learn(direction > 0 ? upper_ : lower_, direction > 0, s.pos, nowMs);
    holdRaw = s.pos;
    idle();
    return true;
}

void StallGuard::learn(Side& side, bool upper, int pos, uint32_t nowMs) {
    bool again = alive(side.haveSpot, side.spotUntilMs, nowMs) && absolute(pos - side.spot) <= kSameSpotRaw;
    if (!again) {
        side.haveSpot = true;
        side.spot = pos;
        side.spotUntilMs = nowMs + kRepeatWithinMs;
        return;
    }
    bool tighter = !alive(side.haveLimit, side.limitUntilMs, nowMs) || (upper ? pos < side.limit : pos > side.limit);
    if (tighter) side.limit = pos;
    side.haveLimit = true;
    side.limitUntilMs = nowMs + kLimitHoldMs;
    side.haveSpot = false;
}

int StallGuard::clamp(int raw, uint32_t nowMs) const {
    if (alive(upper_.haveLimit, upper_.limitUntilMs, nowMs) && raw > upper_.limit) raw = upper_.limit;
    if (alive(lower_.haveLimit, lower_.limitUntilMs, nowMs) && raw < lower_.limit) raw = lower_.limit;
    return raw;
}

void ServoSearch::start(bool found, uint32_t nowMs) {
    searching_ = !found;
    phase_ = Phase::Idle;
    nextMs_ = nowMs + kSearchEveryMs;
    attempts_ = 0;
}

ServoSearch::Step ServoSearch::tick(uint32_t nowMs) {
    if (!searching_ || phase_ == Phase::Asked || static_cast<int32_t>(nowMs - nextMs_) < 0) return Step::Wait;
    switch (phase_) {
        case Phase::Idle:
            phase_ = Phase::Off;
            nextMs_ = nowMs + kPowerOffMs;
            return Step::PowerOff;
        case Phase::Off:
            phase_ = Phase::On;
            nextMs_ = nowMs + kServoWakeMs;
            return Step::PowerOn;
        default:
            phase_ = Phase::Asked;
            return Step::Ping;
    }
}

void ServoSearch::result(bool found, uint32_t nowMs) {
    if (phase_ != Phase::Asked) return;
    ++attempts_;
    searching_ = !found;
    phase_ = Phase::Idle;
    nextMs_ = nowMs + kSearchEveryMs;
}

bool ServoSearch::searching() const {
    return searching_;
}

uint32_t ServoSearch::attempts() const {
    return attempts_;
}

}  // namespace sima
