// Моргание, взгляд, рот и короткие реакции лица.
#include "mien.h"

namespace sima {

namespace {

const uint32_t kBlinkMs = 160;
const uint32_t kBlinkEveryMin = 2500;
const uint32_t kBlinkEveryMax = 6500;
const uint32_t kGlanceMs = 1600;
const uint32_t kGlanceEveryMin = 9000;
const uint32_t kGlanceEveryMax = 20000;
/// Половина цикла talkA/talkB в sima.css.
const uint32_t kMouthMs = 210;
const uint32_t kTalkMinMs = 800;
const uint32_t kTalkMaxMs = 12000;
const uint32_t kTalkPerChar = 70;
const uint32_t kTalkEnterMs = 1500;

bool reached(uint32_t nowMs, uint32_t atMs) {
    return static_cast<int32_t>(nowMs - atMs) >= 0;
}

}  // namespace

uint32_t Mien::random(uint32_t from, uint32_t to) {
    seed_ = seed_ * 1103515245u + 12345u;
    return from + (seed_ >> 8) % (to - from);
}

void Mien::settle(Face face, bool lively, uint32_t nowMs) {
    if (!started_) {
        started_ = true;
        blinkAt_ = nowMs + random(kBlinkEveryMin, kBlinkEveryMax);
        glanceAt_ = nowMs + random(kGlanceEveryMin, kGlanceEveryMax);
    }
    if (face == Face::Talk && face_ != Face::Talk && reached(nowMs, talkUntil_)) talk(0, nowMs);
    if (face != Face::Talk && face_ == Face::Talk) talkUntil_ = nowMs;
    face_ = face;
    lively_ = lively;
}

void Mien::react(Face face, uint32_t ms, uint32_t nowMs, bool look) {
    if (face == Face::Listen && (!lively_ || face_ == Face::Talk || speaking_)) return;
    reaction_ = face;
    reactionUntil_ = nowMs + ms;
    reacting_ = true;
    reactionLook_ = look;
}

bool Mien::reacting(uint32_t nowMs) const {
    return reacting_ && !reached(nowMs, reactionUntil_);
}

void Mien::talk(uint32_t chars, uint32_t nowMs) {
    uint32_t ms = chars ? chars * kTalkPerChar : kTalkEnterMs;
    if (ms < kTalkMinMs) ms = kTalkMinMs;
    if (ms > kTalkMaxMs) ms = kTalkMaxMs;
    if (reached(nowMs, talkUntil_)) talkFrom_ = nowMs;
    talkUntil_ = nowMs + ms;
}

void Mien::speak(uint32_t ms, uint32_t nowMs) {
    if (!speaking_ && reached(nowMs, talkUntil_)) talkFrom_ = nowMs;
    speaking_ = true;
    speakUntil_ = nowMs + ms;
}

void Mien::hush() {
    speaking_ = false;
}

bool Mien::reactionOver(uint32_t nowMs) {
    if (!reacting_ || !reached(nowMs, reactionUntil_)) return false;
    reacting_ = false;
    return true;
}

Frame Mien::at(uint32_t nowMs) {
    Frame f;
    bool reacting = reacting_ && !reached(nowMs, reactionUntil_);
    if (speaking_ && reached(nowMs, speakUntil_)) speaking_ = false;
    f.face = reacting ? reaction_ : speaking_ ? Face::Talk : face_;
    if (!started_ || (!lively_ && !reacting && !speaking_)) return f;
    bool moving = speaking_ || !reached(nowMs, talkUntil_);
    f.mouth = f.face == Face::Talk && moving && ((nowMs - talkFrom_) / kMouthMs) % 2 == 0;
    if (reached(nowMs, blinkAt_ + kBlinkMs)) blinkAt_ = nowMs + random(kBlinkEveryMin, kBlinkEveryMax);
    f.blink = reached(nowMs, blinkAt_);
    if (reached(nowMs, glanceAt_ + kGlanceMs)) glanceAt_ = nowMs + random(kGlanceEveryMin, kGlanceEveryMax);
    f.front = reacting ? reactionLook_ : f.face != Face::Talk && reached(nowMs, glanceAt_);
    return f;
}

}  // namespace sima
