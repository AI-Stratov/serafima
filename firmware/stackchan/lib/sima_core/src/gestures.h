// Жесты головы как последовательности положений и их проигрывание по времени.
#pragma once

#include <cstddef>
#include <cstdint>

#include "behavior.h"

namespace sima {

/// Углы в десятых долях градуса от нуля серв: рыскание влево-вправо, тангаж от нижнего упора вверх; `ms` - время перехода в позу.
struct HeadPose {
    int16_t yaw;
    int16_t pitch;
    uint16_t ms;
};

class Choreographer {
public:
    void play(Gesture gesture, bool idle, bool torque, uint32_t nowMs);
    /// true - пора отправить сервам новую позу.
    bool tick(uint32_t nowMs, HeadPose& out);
    /// Голова ещё в пути: свои сервы трясут корпус.
    bool moving(uint32_t nowMs) const;
    /// true один раз, когда жест кончился и сервы надо отпустить.
    bool releaseDue(uint32_t nowMs);

private:
    void start(const HeadPose* poses, size_t count, uint32_t nowMs);

    Gesture gesture_ = Gesture::None;
    const HeadPose* poses_ = nullptr;
    size_t count_ = 0;
    size_t index_ = 0;
    uint32_t nextMs_ = 0;
    uint32_t idleMs_ = 0;
    bool idle_ = false;
    bool torque_ = true;
    bool released_ = false;
    uint32_t seed_ = 1;
};

}  // namespace sima
