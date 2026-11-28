// Приём звука и разбор WAV.
#include "sound.h"

#include <cstring>

namespace sima {

namespace {

uint32_t le32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) | static_cast<uint32_t>(p[1]) << 8 | static_cast<uint32_t>(p[2]) << 16 |
           static_cast<uint32_t>(p[3]) << 24;
}

uint16_t le16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0] | p[1] << 8);
}

}  // namespace

Intake intake(const ws::Header& h, uint32_t& awaiting, size_t soundMax) {
    if (h.opcode & 0x8) return Intake::Event;
    uint32_t promised = awaiting;
    awaiting = 0;
    if (h.opcode != ws::Binary) return Intake::Event;
    if (!promised || !h.fin || h.length != promised || h.length > soundMax) return Intake::Skip;
    return Intake::Sound;
}

namespace {

/// Хвост после реплики состояния, в который отзыв на касание ещё не звучит.
const uint32_t kAfterSaidMs = 2000;

}  // namespace

bool Speaking::start(bool reaction, uint32_t ms, uint32_t nowMs) {
    if (reaction && said_ && static_cast<int32_t>(nowMs - until_) < 0) return false;
    said_ = !reaction;
    until_ = nowMs + ms + kAfterSaidMs;
    return true;
}

void VoiceHold::hold(uint32_t audio) {
    held_ = true;
    awaiting_ = audio;
}

Intake VoiceHold::frame(const ws::Header& h, size_t soundMax, bool& late) {
    Intake what = intake(h, awaiting_, soundMax);
    late = held_ && what != Intake::Sound && !awaiting_;
    if (late) held_ = false;
    return what;
}

void VoiceHold::done() {
    held_ = false;
}

bool VoiceHold::held() const {
    return held_;
}

void VoiceHold::reset() {
    held_ = false;
    awaiting_ = 0;
}

bool parseWav(const uint8_t* data, size_t len, Wav& out) {
    out = Wav{};
    if (len < 12 || std::memcmp(data, "RIFF", 4) != 0 || std::memcmp(data + 8, "WAVE", 4) != 0) return false;
    bool format = false;
    for (size_t at = 12; at + 8 <= len;) {
        uint32_t size = le32(data + at + 4);
        const uint8_t* body = data + at + 8;
        size_t left = len - at - 8;
        if (std::memcmp(data + at, "fmt ", 4) == 0) {
            if (size < 16 || left < 16) return false;
            if (le16(body) != 1 || le16(body + 2) != 1 || le16(body + 14) != 16) return false;
            out.rate = le32(body + 4);
            if (out.rate < 8000 || out.rate > 48000) return false;
            format = true;
        } else if (std::memcmp(data + at, "data", 4) == 0) {
            if (!format || ((at + 8) & 1)) return false;
            size_t bytes = size < left ? size : left;
            out.samples = reinterpret_cast<const int16_t*>(body);
            out.count = bytes / 2;
            out.ms = static_cast<uint32_t>(static_cast<uint64_t>(out.count) * 1000 / out.rate);
            return out.count > 0;
        }
        if (size > left) return false;
        at += 8 + size + (size & 1);
    }
    return false;
}

}  // namespace sima
