// Окна сна и перевод часов тела в секунды Unix.
#include "bedtime.h"

namespace sima {

namespace {

/// Дни от 1970-01-01 по григорианскому календарю.
int64_t daysFromCivil(int y, int m, int d) {
    y -= m <= 2;
    int64_t era = (y >= 0 ? y : y - 399) / 400;
    int64_t yoe = y - era * 400;
    int64_t doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    int64_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + doe - 719468;
}

constexpr int kFirstYear = 2024;
constexpr int kLastYear = 2100;

int daysIn(int year, int month) {
    static const int kDays[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    bool leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
    return kDays[month - 1] + (month == 2 && leap ? 1 : 0);
}

}  // namespace

uint32_t epochOf(const Civil& at) {
    if (at.year < kFirstYear || at.year > kLastYear || at.month < 1 || at.month > 12) return 0;
    if (at.day < 1 || at.day > daysIn(at.year, at.month)) return 0;
    if (at.hour < 0 || at.hour > 23 || at.minute < 0 || at.minute > 59 || at.second < 0 || at.second > 59) return 0;
    int64_t days = daysFromCivil(at.year, at.month, at.day);
    return static_cast<uint32_t>(days * 86400 + at.hour * 3600 + at.minute * 60 + at.second);
}

Civil civilOf(uint32_t epoch) {
    int64_t days = epoch / 86400;
    uint32_t rest = epoch % 86400;
    int64_t z = days + 719468;
    int64_t era = (z >= 0 ? z : z - 146096) / 146097;
    int64_t doe = z - era * 146097;
    int64_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    int64_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    int64_t mp = (5 * doy + 2) / 153;
    Civil c;
    c.day = static_cast<int>(doy - (153 * mp + 2) / 5 + 1);
    c.month = static_cast<int>(mp < 10 ? mp + 3 : mp - 9);
    c.year = static_cast<int>(yoe + era * 400 + (c.month <= 2));
    c.hour = static_cast<int>(rest / 3600);
    c.minute = static_cast<int>(rest % 3600 / 60);
    c.second = static_cast<int>(rest % 60);
    return c;
}

bool BedTime::set(const SleepPlan& plan) {
    SleepPlan next;
    next.now = 0;
    for (uint8_t i = 0; i < plan.count && next.count < kSleepWindows; ++i) {
        const Window& w = plan.windows[i];
        if (w.from > 0 && w.to > w.from) next.windows[next.count++] = w;
    }
    bool same = next.count == plan_.count;
    for (uint8_t i = 0; same && i < next.count; ++i) {
        same = next.windows[i].from == plan_.windows[i].from && next.windows[i].to == plan_.windows[i].to;
    }
    plan_ = next;
    return !same;
}

bool BedTime::asleepAt(uint32_t epoch) const {
    if (epoch == 0) return false;
    for (uint8_t i = 0; i < plan_.count; ++i) {
        if (plan_.windows[i].from <= epoch && epoch < plan_.windows[i].to) return true;
    }
    return false;
}

}  // namespace sima
