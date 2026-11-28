// Голос Симы: какой кадр сервера - её звук, и сам звук из WAV.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ws.h"

namespace sima {

enum class Intake : uint8_t { Event, Sound, Skip };

/// `awaiting` - размер звука из последнего `voice`, 0 - звука не ждём. Обещанный звук - только следующий кадр данных: служебные кадры между ними ожидание не снимают, а всё прочее снимает.
Intake intake(const ws::Header& h, uint32_t& awaiting, size_t soundMax);

/// Реплика со звуком придерживается до своего двоичного кадра, чтобы подпись и голос появились вместе.
class VoiceHold {
public:
    void hold(uint32_t audio);
    /// Что делать с кадром. `late` - придержанная реплика звука не дождалась: она уходит одной подписью и больше не придержана.
    Intake frame(const ws::Header& h, size_t soundMax, bool& late);
    /// Звук прочитан, не уместился или оборвался: реплика больше не придержана.
    void done();
    bool held() const;
    void reset();

private:
    bool held_ = false;
    uint32_t awaiting_ = 0;
};

/// Что звучит: реплика состояния обрывает любой звук, а отзыв на касание не обрывает реплику состояния и не наступает ей на хвост.
class Speaking {
public:
    /// true - звук длиной `ms` играть сейчас.
    bool start(bool reaction, uint32_t ms, uint32_t nowMs);

private:
    bool said_ = false;
    uint32_t until_ = 0;
};

struct Wav {
    const int16_t* samples = nullptr;
    size_t count = 0;
    uint32_t rate = 0;
    uint32_t ms = 0;
};

/// Только PCM 16 бит моно; `data` выровнен на два байта, отсчёты указывают внутрь него.
bool parseWav(const uint8_t* data, size_t len, Wav& out);

}  // namespace sima
