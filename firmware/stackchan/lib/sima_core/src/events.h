// События сервера Симы, которые нужны телу, и сообщения тела серверу.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

#include "bedtime.h"

namespace sima {

/// Зеркало `Pose` из serafima-protocol: поза по смыслу; `Unknown` - позы, которой эта прошивка ещё не знает.
enum class Pose : uint8_t { Waiting, Bored, Impatient, Thinking, Working, Talking, Done, Trouble, Tired, Asleep, Dreaming, Urgent, Asking, Note, Unknown };

/// Зеркало `Light`: свет экрана по смыслу, яркость к нему подбирает тело. `Low` - тускло по тёмной комнате, но не ночь.
enum class Light : uint8_t { Full, Soft, Low, Dim, Off, Unknown };

/// Зеркало `Reaction`.
enum class Reaction : uint8_t {
    Listening,
    Startled,
    Pleased,
    Indignant,
    Noticed,
    Dizzy,
    Upturned,
    FellForward,
    FellBack,
    FellLeft,
    FellRight,
    Calmed,
    Unknown
};

/// Зеркало `Touch`: что владелец сделал с телом.
enum class Touch : uint8_t { Poke, Pet, Braid, Near, Shake, Upturn, FallForward, FallBack, FallLeft, FallRight, Settle };

/// Зеркало `Room`: свет в комнате; `Unknown` - замера ещё не было, серверу не шлётся.
enum class Room : uint8_t { Dark, Dusk, Bright, Unknown };

/// С ключом тела сервер шлёт только это: текста ответов, вопросов и срочного телу не приходит, непрочитанное - одним числом, фраза реакции и подпись `voice` - реплики из набора самой Симы.
struct Event {
    enum class Kind : uint8_t { Hello, Face, React, Spoke, Voice, Sleep, Listen, Unread, Other };
    Kind kind = Kind::Other;
    Pose pose = Pose::Unknown;
    Light light = Light::Unknown;
    Reaction reaction = Reaction::Unknown;
    std::string persona;
    uint32_t chars = 0;
    std::string text;
    /// Размер WAV, который придёт следующим двоичным кадром; 0 - звука не будет.
    uint32_t audio = 0;
    /// Реплика - отзыв на касание: она уступает звучащей реплике состояния.
    bool yields = false;
    /// Для `Sleep`: сон владельца окнами.
    SleepPlan sleep;
    /// Для `Listen`: окно голоса открыто, записать не дольше стольких секунд, но и не дольше `kListenMaxSeconds`.
    uint32_t seconds = 0;
    /// Для `Unread`: сколько сообщений Симы владелец не видел; текста и времени сервер телу не шлёт.
    uint32_t count = 0;
};

/// Больше тело не пишет, что бы ни прислал сервер: буфер записи в PSRAM рассчитан на столько.
constexpr uint32_t kListenMaxSeconds = 15;

/// `data` - начало кадра, `total` - его полная длина: длинный кадр не для тела, он пропускается без разбора.
bool parseEvent(const char* data, size_t len, size_t total, Event& out);

/// Тело шлёт серверу касание, свет в комнате и в окне голоса - обещание звука.
std::string touchMessage(Touch touch);
std::string roomMessage(Room room);
/// Следом идут двоичные кадры, всего `bytes` байт WAV; ноль - речи не было, кадров нет.
std::string speechMessage(uint32_t bytes);

/// Сколько байт `text` влезает в `max`, не разрезая символ UTF-8.
size_t fitUtf8(const std::string& text, size_t max);

}  // namespace sima
