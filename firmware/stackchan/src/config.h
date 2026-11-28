// Постоянные прошивки: выводы платы и тела, время.
#pragma once

#include <cstddef>
#include <cstdint>

namespace cfg {

/// Шина серв SCS0009 у тела A180 - UART на выводах M-Bus, как в прошивке M5Stack StackChan.
constexpr int kServoTx = 6;
constexpr int kServoRx = 7;
constexpr uint32_t kServoBaud = 1000000;
constexpr uint8_t kYawId = 1;
constexpr uint8_t kPitchId = 2;
/// Нули серв по умолчанию, в единицах серва; свои у каждого робота лежат в NVS (`HeadZeros`).
constexpr int kYawZero = 460;
constexpr int kPitchZero = 620;
constexpr int16_t kYawMin = -1280;
constexpr int16_t kYawMax = 1280;
constexpr int16_t kPitchMin = 30;
constexpr int16_t kPitchMax = 870;

/// Расширитель PY32 в теле на внутренней шине I2C: вывод 0 включает питание серв, вывод 13 ведёт ленту светодиодов.
constexpr uint8_t kExpanderAddr = 0x6F;
constexpr uint8_t kServoPowerPin = 0;
constexpr uint8_t kLedPin = 13;
constexpr uint8_t kLedCount = 12;

/// Радар на Grove: 0 - нет, 1 - LD2410C, 2 - MR24HPC1. Выводы - порт C у CoreS3.
#ifndef SIMA_RADAR
#define SIMA_RADAR 0
#endif
constexpr int kRadarRx = 18;
constexpr int kRadarTx = 17;
constexpr uint32_t kAwayAfterMs = 10 * 60 * 1000;
constexpr uint32_t kTouchHereMs = 5 * 60 * 1000;

constexpr uint32_t kPingEveryMs = 25000;
/// Полуоткрытое соединение после обрыва Wi-Fi или перезагрузки сервера не закрывается само: без вестей столько времени оно считается мёртвым.
constexpr uint32_t kSilentForMs = 60000;
constexpr uint32_t kConnectWithinMs = 15000;
constexpr uint32_t kRetryMaxMs = 60000;
/// Тело читает только короткие события; длинные (история разговора) пропускаются, не занимая память.
constexpr size_t kFrameKeep = 4096;
/// Звук реплики приходит целиком в PSRAM; длиннее этого кадр сливается, не занимая память, и остаётся одна подпись.
constexpr size_t kSoundMax = 512 * 1024;
/// Фраза реакции и подпись реплики в байтах UTF-8, с запасом на кириллицу; длиннее обрезается по границе символа.
constexpr size_t kVoiceTextMax = 192;
/// Громкость голоса для M5.Speaker.setVolume, подбирается на слух.
constexpr uint8_t kVolume = 160;
/// Хвост звука ещё в очереди I2S, когда буфер уже прочитан: динамик выключается чуть позже, иначе щелчок.
constexpr uint32_t kSpeakerTailMs = 250;
/// Микрофон берёт задачу и буферы DMA во внутренней памяти, около 8 КБ. Если сплошного куска меньше этого, окно не открывается: внутренняя память нужна mbedTLS, и после обрыва переподключение без запаса может не пройти. Сколько хватает на самом деле, показывают строки «окно голоса» в журнале.
constexpr size_t kMicInternalMin = 16 * 1024;
/// Звук окна голоса уходит серверу кадрами не больше этого: столько он принимает от тела за раз.
constexpr size_t kSpeechFrame = 32 * 1024;

constexpr uint32_t kSetupHoldMs = 3000;
/// Журнал по USB копится, пока порт на маке закрыт, и при открытии отдаётся с конца этого запаса: монитор, переподключившийся после сброса, видит строки запуска.
constexpr size_t kLogKeep = 4096;

}  // namespace cfg
