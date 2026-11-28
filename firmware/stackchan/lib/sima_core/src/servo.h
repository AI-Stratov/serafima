// Обратная связь серв SCS0009 и защита от упора.
#pragma once

#include <cstddef>
#include <cstdint>

namespace sima {

/// Число байт обратной связи SCS0009: подряд регистры 56-70 (положение, скорость, нагрузка, напряжение, температура, ход, ток), слова старшим байтом вперёд.
constexpr size_t kServoFeedbackLen = 15;
constexpr int kServoRawMax = 1000;

struct ServoSample {
    int pos;
    /// Модули: знак показывает только направление.
    int current;
    int load;
};

/// false - положение вне шкалы серв, ответ испорчен.
bool decodeServoFeedback(const uint8_t* mem, ServoSample& out);

/// Ноль серва годен, пока лежит на шкале и не дальше окна от заводского: голова, собранная иначе, укладывается в окно, а перепутанная серва или чужая шкала нет.
constexpr int kZeroWindow = 200;
bool validServoZero(int raw, int factory);

/// Защита от упора по правилам заводской прошивки M5Stack (MIT): серва далеко от цели, стоит на месте, а ток или нагрузка скачут два замера подряд. Тогда цель становится текущим положением, то есть усилие снимается. Пока серва идёт по заданному времени перехода, она может стоять и под нагрузкой, поэтому упор ищется только после него. Граница ставится, лишь когда упёрлись второй раз в том же месте, и живёт недолго.
class StallGuard {
public:
    /// Новая цель в единицах серва с временем перехода: прежние замеры забываются, опрос включается.
    void aim(int targetRaw, uint16_t travelMs, uint32_t nowMs);
    /// Пора снять обратную связь.
    bool due(uint32_t nowMs) const;
    /// Замер снят. true - упор: серву надо остановить на `holdRaw`.
    bool feed(const ServoSample& sample, uint32_t nowMs, int& holdRaw);
    /// Серва не ответила: после нескольких промахов подряд опрос выключается до новой цели.
    void miss(uint32_t nowMs);
    /// Серва отпущена или выключена: опрашивать нечего.
    void idle();
    /// Забывает и запомненные границы: серву отпустили, нули изменились.
    void reset();
    /// Цель, не выходящая за границы, в которые упёрлись дважды.
    int clamp(int raw, uint32_t nowMs) const;

private:
    struct Side {
        bool haveSpot = false;
        int spot = 0;
        uint32_t spotUntilMs = 0;
        bool haveLimit = false;
        int limit = 0;
        uint32_t limitUntilMs = 0;
    };

    void forget();
    void learn(Side& side, bool upper, int pos, uint32_t nowMs);

    bool active_ = false;
    int target_ = 0;
    uint32_t sampledMs_ = 0;
    uint32_t aimedMs_ = 0;
    uint16_t travelMs_ = 0;
    bool havePrev_ = false;
    int prevPos_ = 0;
    int prevCurrent_ = 0;
    int prevLoad_ = 0;
    int prevDirection_ = 0;
    int confirmed_ = 0;
    int misses_ = 0;
    Side lower_;
    Side upper_;
};

/// Сервы просыпаются не сразу после подачи питания: раньше этого они не отвечают.
constexpr uint32_t kServoWakeMs = 500;

/// Сервы, не ответившие при старте, ищутся снова: питание серв снимается, подаётся заново, и после пробуждения их опрашивают. Так раз в период, пока не найдутся.
class ServoSearch {
public:
    enum class Step : uint8_t { Wait, PowerOff, PowerOn, Ping };
    /// `found` - ответили ли сервы при старте.
    void start(bool found, uint32_t nowMs);
    /// Что делать сейчас; каждый шаг, кроме Wait, выдаётся один раз, после Ping - ждать `result`.
    Step tick(uint32_t nowMs);
    void result(bool found, uint32_t nowMs);
    bool searching() const;
    /// Сколько опросов было после старта.
    uint32_t attempts() const;

private:
    enum class Phase : uint8_t { Idle, Off, On, Asked };

    bool searching_ = false;
    Phase phase_ = Phase::Idle;
    uint32_t nextMs_ = 0;
    uint32_t attempts_ = 0;
};

}  // namespace sima
