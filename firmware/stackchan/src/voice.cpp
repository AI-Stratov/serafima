// Голос Симы через динамик.
#include "voice.h"

#include <M5Unified.h>

#include "config.h"
#include "heap.h"
#include "sound.h"

namespace voice {

namespace {

uint8_t* sounding = nullptr;
bool on = false;
uint32_t quietAt = 0;
sima::Speaking speaking;

void release() {
    if (!sounding) return;
    M5.Speaker.stop();
    while (M5.Speaker.isPlaying()) delay(1);
    free(sounding);
    sounding = nullptr;
}

}  // namespace

uint32_t play(uint8_t* wav, size_t len, bool yields, uint32_t nowMs) {
    sima::Wav w;
    if (!sima::parseWav(wav, len, w)) {
        Serial.printf("голос: %u байт - не WAV PCM 16 бит моно\n", static_cast<unsigned>(len));
        free(wav);
        return 0;
    }
    if (!speaking.start(yields, w.ms, nowMs)) {
        Serial.println("голос: отзыв на касание не перебивает реплику");
        free(wav);
        return 0;
    }
    release();
    M5.Speaker.setVolume(cfg::kVolume);
    on = true;
    quietAt = nowMs;
    if (!M5.Speaker.playRaw(w.samples, w.count, w.rate, false, 1, 0, true)) {
        heapReport("голос: динамик не запустился");
        free(wav);
        return 0;
    }
    sounding = wav;
    heapReport("голос");
    return w.ms;
}

void hush() {
    release();
    if (on) M5.Speaker.end();
    on = false;
}

/// Динамик держит задачу и буферы DMA во внутренней памяти, которая нужна TLS: между репликами он выключен.
void tick(uint32_t nowMs) {
    if (sounding && !M5.Speaker.isPlaying()) {
        free(sounding);
        sounding = nullptr;
        quietAt = nowMs;
    }
    if (on && !sounding && nowMs - quietAt >= cfg::kSpeakerTailMs) {
        M5.Speaker.end();
        on = false;
    }
}

}  // namespace voice
