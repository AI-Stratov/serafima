// Сенсор Si12T на внутренней шине I2C; настройка - как в прошивке M5Stack StackChan (MIT).
#include "head.h"

#include <M5Unified.h>

#include "touch.h"

namespace head {

namespace {

const uint8_t kAddr = 0x68;
const uint32_t kI2cHz = 100000;
const uint8_t kSensitivity[] = {0x02, 0x03, 0x04, 0x05, 0x06};
const uint8_t kCtrl1 = 0x08;
const uint8_t kCtrl2 = 0x09;
const uint8_t kRefRst1 = 0x0A;
const uint8_t kOutput1 = 0x10;
/// Низкая чувствительность, третья ступень.
const uint8_t kLevel = 0x33;
const uint32_t kEveryMs = 50;

bool present = false;
uint32_t readMs = 0;
sima::HeadStroke stroke;

bool write(uint8_t reg, uint8_t value) {
    return M5.In_I2C.writeRegister8(kAddr, reg, value, kI2cHz);
}

}  // namespace

bool begin() {
    present = M5.In_I2C.scanID(kAddr, kI2cHz);
    if (present) {
        for (uint8_t reg = kRefRst1; reg <= kRefRst1 + 5; ++reg) present &= write(reg, 0x00);
        present &= write(kCtrl2, 0x0F) && write(kCtrl2, 0x07) && write(kCtrl1, 0x22);
        for (uint8_t reg : kSensitivity) present &= write(reg, kLevel);
    }
    Serial.printf("голова: сенсор касания %s\n", present ? "есть" : "не ответил");
    return present;
}

bool stroked(uint32_t nowMs) {
    if (!present || nowMs - readMs < kEveryMs) return false;
    readMs = nowMs;
    return stroke.feed(M5.In_I2C.readRegister8(kAddr, kOutput1, kI2cHz));
}

}  // namespace head
