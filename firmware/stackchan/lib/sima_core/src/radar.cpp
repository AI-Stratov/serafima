// Разбор кадров радаров присутствия.
#include "radar.h"

namespace sima {

namespace {

const uint8_t kLdHead[4] = {0xF4, 0xF3, 0xF2, 0xF1};
const uint8_t kLdTail[4] = {0xF8, 0xF7, 0xF6, 0xF5};

}  // namespace

bool Ld2410Parser::feed(uint8_t byte) {
    if (len_ < 4) {
        if (byte == kLdHead[len_]) {
            buf_[len_++] = byte;
        } else {
            len_ = byte == kLdHead[0] ? 1 : 0;
            buf_[0] = byte;
        }
        return false;
    }
    buf_[len_++] = byte;
    if (len_ < 6) return false;
    size_t data = static_cast<size_t>(buf_[4]) | (static_cast<size_t>(buf_[5]) << 8);
    size_t total = 6 + data + 4;
    if (data < 3 || total > sizeof(buf_)) {
        len_ = 0;
        return false;
    }
    if (len_ < total) return false;
    len_ = 0;
    for (int i = 0; i < 4; ++i) {
        if (buf_[6 + data + i] != kLdTail[i]) return false;
    }
    if (buf_[7] != 0xAA) return false;
    target_ = buf_[8] != 0;
    return true;
}

bool Mr24Parser::feed(uint8_t byte) {
    if (len_ == 0 && byte != 0x53) return false;
    if (len_ == 1 && byte != 0x59) {
        len_ = byte == 0x53 ? 1 : 0;
        return false;
    }
    buf_[len_++] = byte;
    if (len_ < 6) return false;
    size_t data = (static_cast<size_t>(buf_[4]) << 8) | buf_[5];
    size_t total = 6 + data + 3;
    if (total > sizeof(buf_)) {
        len_ = 0;
        return false;
    }
    if (len_ < total) return false;
    len_ = 0;
    if (buf_[total - 2] != 0x54 || buf_[total - 1] != 0x43) return false;
    uint8_t sum = 0;
    for (size_t i = 0; i < 6 + data; ++i) sum = static_cast<uint8_t>(sum + buf_[i]);
    if (sum != buf_[6 + data]) return false;
    if (buf_[2] != 0x80 || buf_[3] != 0x01 || data < 1) return false;
    target_ = buf_[6] != 0;
    return true;
}

void PresenceFilter::seen(bool target, uint32_t nowMs) {
    if (!heard_ || target) lastSeenMs_ = nowMs;
    heard_ = true;
}

void PresenceFilter::touched(uint32_t nowMs) {
    touchedMs_ = nowMs;
    touched_ = true;
}

Presence PresenceFilter::state(uint32_t nowMs) const {
    if (touched_ && nowMs - touchedMs_ < touchHoldMs_) return Presence::Here;
    if (!heard_) return Presence::Unknown;
    return nowMs - lastSeenMs_ < awayAfterMs_ ? Presence::Here : Presence::Away;
}

}  // namespace sima
