// Сон владельца окнами от сервера: тело без связи гасит экран по ним, часы берёт у встроенных.
#pragma once

#include <cstdint>

namespace sima {

constexpr uint8_t kSleepWindows = 10;

/// Секунды Unix, окно `[from, to)`.
struct Window {
    uint32_t from = 0;
    uint32_t to = 0;
};

/// То, что сервер присылает телу: свои часы `now` (0 - не прислал) и готовые окна. Правила сна считает он один.
struct SleepPlan {
    uint32_t now = 0;
    uint8_t count = 0;
    Window windows[kSleepWindows];
};

/// Окна лежат и после перезагрузки. Кончились окна - тело ведёт себя как без расписания.
class BedTime {
public:
    /// true - окна другие, чем были: их стоит сохранить.
    bool set(const SleepPlan& plan);
    /// Часы неизвестны (`epoch` 0) - не спит.
    bool asleepAt(uint32_t epoch) const;
    /// Связь есть - ночью лицо ведёт сервер, окна нужны, только пока её нет.
    bool inBed(bool online, uint32_t epoch) const { return !online && asleepAt(epoch); }
    const SleepPlan& plan() const { return plan_; }

private:
    SleepPlan plan_;
};

struct Civil {
    int year = 0;
    int month = 0;
    int day = 0;
    int hour = 0;
    int minute = 0;
    int second = 0;
};

/// Секунды Unix по календарному времени UTC; 0 - часам нельзя верить: год не из этого века (часы без питания стоят на 2000-м), 31 февраля, 25 часов.
uint32_t epochOf(const Civil& at);
Civil civilOf(uint32_t epoch);

}  // namespace sima
