// Жесты головы и их проигрывание.
#include "gestures.h"

namespace sima {

namespace {

const HeadPose kHome[] = {{0, 200, 800}};
const HeadPose kNod[] = {{0, 120, 250}, {0, 210, 250}, {0, 140, 220}, {0, 200, 300}};
const HeadPose kPonder[] = {{120, 260, 1400}, {120, 260, 900}, {-100, 250, 2200}, {-100, 250, 700}, {0, 230, 1400}};
const HeadPose kFocus[] = {{0, 90, 900}};
const HeadPose kFocusIdle[] = {{40, 90, 700}, {-30, 100, 900}, {0, 90, 700}};
const HeadPose kBob[] = {{0, 215, 250}, {0, 195, 300}, {0, 205, 250}};
const HeadPose kDroop[] = {{60, 50, 1500}};
const HeadPose kSlump[] = {{0, 60, 2000}};
const HeadPose kRest[] = {{0, 30, 2500}};
const HeadPose kGlance[] = {{-150, 220, 700}, {-150, 220, 1500}, {0, 200, 900}};
const HeadPose kReach[] = {{0, 300, 500}, {0, 260, 350}, {0, 310, 450}, {0, 280, 600}};
const HeadPose kAttend[] = {{-90, 250, 900}};
const HeadPose kAttendIdle[] = {{90, 250, 1200}, {90, 250, 1500}, {-90, 250, 1200}};
const HeadPose kLean[] = {{70, 290, 600}, {70, 290, 2000}};
const HeadPose kRecoil[] = {{0, 300, 150}, {0, 300, 600}};
const HeadPose kAvert[] = {{-350, 210, 200}, {-350, 210, 900}};
const HeadPose kRegard[] = {{0, 260, 500}, {0, 260, 1500}};
/// Опустила взгляд на записку и снова подняла на владельца.
const HeadPose kRegardIdle[] = {{0, 200, 700}, {0, 200, 1500}, {0, 260, 700}};

struct Steps {
    const HeadPose* poses;
    size_t count;
};

template <size_t N>
Steps steps(const HeadPose (&poses)[N]) {
    return {poses, N};
}

Steps first(Gesture g) {
    switch (g) {
        case Gesture::Home: return steps(kHome);
        case Gesture::Nod: return steps(kNod);
        case Gesture::Ponder: return steps(kPonder);
        case Gesture::Focus: return steps(kFocus);
        case Gesture::Bob: return steps(kBob);
        case Gesture::Droop: return steps(kDroop);
        case Gesture::Slump: return steps(kSlump);
        case Gesture::Rest: return steps(kRest);
        case Gesture::Reach: return steps(kReach);
        case Gesture::Attend: return steps(kAttend);
        case Gesture::Lean: return steps(kLean);
        case Gesture::Recoil: return steps(kRecoil);
        case Gesture::Avert: return steps(kAvert);
        case Gesture::Regard: return steps(kRegard);
        case Gesture::None: break;
    }
    return {nullptr, 0};
}

Steps again(Gesture g) {
    switch (g) {
        case Gesture::Home: return steps(kGlance);
        case Gesture::Ponder: return steps(kPonder);
        case Gesture::Focus: return steps(kFocusIdle);
        case Gesture::Bob: return steps(kBob);
        case Gesture::Reach: return steps(kReach);
        case Gesture::Attend: return steps(kAttendIdle);
        case Gesture::Regard: return steps(kRegardIdle);
        default: break;
    }
    return {nullptr, 0};
}

/// Паузы между повторами: говорящая голова покачивается часто, остальные шевелятся редко, чтобы не тянуть на себя внимание.
uint32_t pause(Gesture g, uint32_t& seed) {
    seed = seed * 1103515245u + 12345u;
    uint32_t jitter = (seed >> 16) % 1000;
    if (g == Gesture::Bob) return 400 + jitter;
    return 15000 + jitter * 15;
}

}  // namespace

void Choreographer::play(Gesture gesture, bool idle, bool torque, uint32_t nowMs) {
    gesture_ = gesture;
    idle_ = idle;
    torque_ = torque;
    released_ = false;
    seed_ ^= nowMs;
    Steps s = first(gesture);
    start(s.poses, s.count, nowMs);
}

void Choreographer::start(const HeadPose* poses, size_t count, uint32_t nowMs) {
    poses_ = poses;
    count_ = count;
    index_ = 0;
    nextMs_ = nowMs;
}

bool Choreographer::tick(uint32_t nowMs, HeadPose& out) {
    if (index_ >= count_ && idle_ && static_cast<int32_t>(nowMs - idleMs_) >= 0) {
        Steps s = again(gesture_);
        start(s.poses, s.count, nowMs);
        if (s.count == 0) idle_ = false;
    }
    if (index_ >= count_ || static_cast<int32_t>(nowMs - nextMs_) < 0) return false;
    out = poses_[index_++];
    bool mirror = gesture_ != Gesture::Ponder && gesture_ != Gesture::Attend && (seed_ & 0x10000u);
    if (mirror) out.yaw = static_cast<int16_t>(-out.yaw);
    nextMs_ = nowMs + out.ms;
    if (index_ >= count_) idleMs_ = nextMs_ + pause(gesture_, seed_);
    return true;
}

bool Choreographer::moving(uint32_t nowMs) const {
    return index_ < count_ || static_cast<int32_t>(nowMs - nextMs_) < 0;
}

bool Choreographer::releaseDue(uint32_t nowMs) {
    if (torque_ || released_ || index_ < count_ || static_cast<int32_t>(nowMs - nextMs_) < 0) return false;
    released_ = true;
    return true;
}

}  // namespace sima
