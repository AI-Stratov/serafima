// Разбор кадров радаров присутствия LD2410C и MR24HPC1 и сглаживание их ответа.
#pragma once

#include <cstddef>
#include <cstdint>

namespace sima {

enum class Presence : uint8_t { Unknown, Here, Away };

/// Кадр отчёта LD2410C: F4 F3 F2 F1, длина LE, тип, AA, состояние цели, ..., 55 00, F8 F7 F6 F5.
class Ld2410Parser {
public:
    /// true - собран кадр отчёта, его итог в `target()`.
    bool feed(uint8_t byte);
    bool target() const { return target_; }

private:
    uint8_t buf_[64] = {};
    size_t len_ = 0;
    bool target_ = false;
};

/// Кадр MR24HPC1: 53 59, управляющее слово, команда, длина BE, данные, сумма, 54 43; присутствие - слово 0x80, команда 0x01.
class Mr24Parser {
public:
    bool feed(uint8_t byte);
    bool target() const { return target_; }

private:
    uint8_t buf_[32] = {};
    size_t len_ = 0;
    bool target_ = false;
};

/// Человек сидит неподвижно, а радар теряет его на секунды: «ушёл» засчитывается только после долгой тишины, в том числе после включения. Пока радар не прислал ни одного кадра, присутствие неизвестно - так тело без радара не засыпает.
class PresenceFilter {
public:
    PresenceFilter(uint32_t awayAfterMs, uint32_t touchHoldMs) : awayAfterMs_(awayAfterMs), touchHoldMs_(touchHoldMs) {}
    void seen(bool target, uint32_t nowMs);
    /// Касание экрана - владелец рядом, даже если радар его не видит.
    void touched(uint32_t nowMs);
    Presence state(uint32_t nowMs) const;

private:
    uint32_t awayAfterMs_;
    uint32_t touchHoldMs_;
    uint32_t lastSeenMs_ = 0;
    uint32_t touchedMs_ = 0;
    bool heard_ = false;
    bool touched_ = false;
};

}  // namespace sima
