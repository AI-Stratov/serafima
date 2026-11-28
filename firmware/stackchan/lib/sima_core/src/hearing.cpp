// Окно голоса тела.
#include "hearing.h"

#include <cmath>

namespace sima {

void Listening::start(uint32_t maxMs) {
    *this = Listening{};
    max_ = maxMs;
}

Listening::Step Listening::feed(float level, uint32_t chunkMs) {
    heard_ += chunkMs;
    if (heard_ <= kSettleMs) return Step::More;
    if (level > peak_) peak_ = level;
    if (level >= 1 && (floor_ < 0 || level < floor_)) floor_ = level;
    float threshold = floor() * 3 > kSpeechRms ? floor() * 3 : kSpeechRms;
    if (level > threshold) {
        loud_ = loud_ < 255 ? loud_ + 1 : loud_;
        quiet_ = 0;
        if (loud_ >= kStartChunks) spoke_ = true;
    } else {
        loud_ = 0;
        quiet_ += chunkMs;
    }
    if (spoke_ && quiet_ >= kPauseMs) return Step::Spoke;
    if (!spoke_ && heard_ >= kWaitMs) return Step::Silent;
    if (heard_ >= max_) return spoke_ ? Step::Spoke : Step::Silent;
    return Step::More;
}

bool sameSession(uint32_t window, uint32_t now) {
    return window != 0 && window == now;
}

float rms(const int16_t* samples, size_t count) {
    if (count == 0) return 0;
    double sum = 0;
    for (size_t i = 0; i < count; ++i) sum += static_cast<double>(samples[i]) * samples[i];
    return static_cast<float>(std::sqrt(sum / count));
}

namespace {

void le16(uint8_t* at, uint16_t v) {
    at[0] = static_cast<uint8_t>(v);
    at[1] = static_cast<uint8_t>(v >> 8);
}

void le32(uint8_t* at, uint32_t v) {
    for (int i = 0; i < 4; ++i) at[i] = static_cast<uint8_t>(v >> (8 * i));
}

}  // namespace

void wavHeader(uint8_t out[44], uint32_t samples, uint32_t rate) {
    uint32_t data = samples * 2;
    const char* tags[] = {"RIFF", "WAVE", "fmt ", "data"};
    const size_t at[] = {0, 8, 12, 36};
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 4; ++j) out[at[i] + j] = static_cast<uint8_t>(tags[i][j]);
    le32(out + 4, 36 + data);
    le32(out + 16, 16);
    le16(out + 20, 1);
    le16(out + 22, 1);
    le32(out + 24, rate);
    le32(out + 28, rate * 2);
    le16(out + 32, 2);
    le16(out + 34, 16);
    le32(out + 40, data);
}

}  // namespace sima
