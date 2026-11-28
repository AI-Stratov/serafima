// Окно голоса.
#include "ear.h"

#include <M5Unified.h>

#include <atomic>

#include "chime.h"
#include "config.h"
#include "hearing.h"
#include "heap.h"
#include "link.h"

namespace ear {

namespace {

constexpr uint32_t kRate = 16000;
/// Кусок записи: по нему решается, идёт ли ещё речь.
constexpr size_t kChunk = kRate / 10;
constexpr uint32_t kChunkMs = 100;
/// Микрофон перестал отдавать куски: окно закрывается само, иначе динамик молчал бы до перезагрузки.
constexpr uint32_t kStuckMs = 3000;

uint8_t* wav = nullptr;
size_t chunks = 0;
size_t queued = 0;
size_t seen = 0;
uint32_t untilMs = 0;
uint32_t owner = 0;
std::atomic<size_t> filled{0};
sima::Listening listening;

int16_t* samples() {
    return reinterpret_cast<int16_t*>(wav + 44);
}

/// Зовётся задачей микрофона, когда кусок записан.
void released(void*, void*, size_t) {
    filled.fetch_add(1);
}

/// Микрофону всегда стоят в очереди два куска: запись идёт без пропусков.
void refill() {
    while (queued < chunks && queued < filled.load() + 2) {
        if (!M5.Mic.record(samples() + queued * kChunk, kChunk, kRate, false)) return;
        ++queued;
    }
}

void finish(bool spoke) {
    M5.Mic.end();
    M5.Mic.setBufferReleaseCallback(nullptr, nullptr);
    heapReport("окно голоса: микрофон выключен");
    size_t count = seen * kChunk;
    if (!spoke || count == 0) {
        free(wav);
        wav = nullptr;
        uplink::speech(nullptr, 0, owner);
        return;
    }
    sima::wavHeader(wav, count, kRate);
    uplink::speech(wav, 44 + count * 2, owner);
    wav = nullptr;
}

}  // namespace

bool start(uint32_t seconds, uint32_t session, uint32_t nowMs) {
    if (wav) return false;
    owner = session;
    heapReport("окно голоса: перед микрофоном");
    if (heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL) < cfg::kMicInternalMin) {
        Serial.println("окно голоса: мало внутренней памяти, микрофон не включаю");
        uplink::speech(nullptr, 0, session);
        return false;
    }
    chunks = seconds * 1000 / kChunkMs;
    wav = static_cast<uint8_t*>(heap_caps_malloc(44 + chunks * kChunk * 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!wav) {
        Serial.printf("окно голоса: нет %u байт в PSRAM\n", static_cast<unsigned>(44 + chunks * kChunk * 2));
        uplink::speech(nullptr, 0, session);
        return false;
    }
    M5.Speaker.setVolume(cfg::kVolume);
    M5.Speaker.playRaw(chime::kListen, chime::kListenCount, chime::kRate, false, 1, 0, true);
    while (M5.Speaker.isPlaying()) delay(1);
    delay(cfg::kSpeakerTailMs);
    M5.Speaker.end();
    queued = seen = 0;
    filled.store(0);
    M5.Mic.setBufferReleaseCallback(nullptr, released);
    if (!M5.Mic.begin()) {
        Serial.println("окно голоса: микрофон не включился");
        finish(false);
        return false;
    }
    listening.start(seconds * 1000);
    untilMs = nowMs + seconds * 1000 + kStuckMs;
    refill();
    heapReport("окно голоса: микрофон пишет");
    return true;
}

bool busy() {
    return wav != nullptr;
}

void tick(uint32_t nowMs) {
    if (!wav) return;
    if (static_cast<int32_t>(nowMs - untilMs) > 0) {
        Serial.printf("окно голоса: микрофон отдал %u кусков из %u, закрываю\n", static_cast<unsigned>(filled.load()),
                      static_cast<unsigned>(chunks));
        finish(listening.spoke());
        return;
    }
    while (seen < filled.load()) {
        float level = sima::rms(samples() + seen * kChunk, kChunk);
        ++seen;
        sima::Listening::Step step = listening.feed(level, kChunkMs);
        if (step != sima::Listening::Step::More) {
            Serial.printf("окно голоса: %s, %u мс, шум %.0f, пик %.0f\n",
                          step == sima::Listening::Step::Spoke ? "речь" : "речи нет",
                          static_cast<unsigned>(seen * kChunkMs), listening.floor(), listening.peak());
            finish(step == sima::Listening::Step::Spoke);
            return;
        }
    }
    refill();
}

}  // namespace ear
