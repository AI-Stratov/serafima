// Голос Симы через динамик CoreS3: звук играет задача динамика, цикл не ждёт.
#pragma once

#include <Arduino.h>

namespace voice {

/// Забирает буфер и освобождает его сам, когда звук доиграл или его сменил следующий. Возвращает длину звука в мс, 0 - звук не сыгран. `yields` - отзыв на касание: реплику состояния он не обрывает.
uint32_t play(uint8_t* wav, size_t len, bool yields, uint32_t nowMs);
void tick(uint32_t nowMs);
/// Обрывает звук и сразу выключает динамик: шину I2S забирает микрофон.
void hush();

}  // namespace voice
