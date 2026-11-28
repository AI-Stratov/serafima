// Окно голоса тела: когда речь кончилась и как отдать записанное серверу.
#pragma once

#include <cstddef>
#include <cstdint>

namespace sima {

/// Решает по громкости кусков, когда хватит слушать. Речь - громче порога и втрое громче шума комнаты, так что и в шумной комнате окно кончается по паузе. Шум - самый тихий кусок окна: паузы между словами тише фона в комнате не бывают. Ровный ноль - микрофон ещё не отдаёт звук, это не тишина комнаты. После речи тишина `kPauseMs` - конец; речи нет `kWaitMs` с начала - конец без звука. Первые `kSettleMs` не слушаются: там хвост тона и шорох поглаживания.
class Listening {
public:
    static constexpr uint32_t kPauseMs = 1000;
    static constexpr uint32_t kWaitMs = 5000;
    static constexpr uint32_t kSettleMs = 400;
    /// Слабее этого речью не считается и в тихой комнате: шорох и вентилятор не держат окно открытым.
    static constexpr float kSpeechRms = 600.0f;
    /// Речь начинается с двух громких кусков подряд: щелчок или стук один кусок.
    static constexpr uint8_t kStartChunks = 2;

    enum class Step : uint8_t { More, Spoke, Silent };

    void start(uint32_t maxMs);
    /// Громкость очередного куска длиной `chunkMs`.
    Step feed(float rms, uint32_t chunkMs);
    bool spoke() const { return spoke_; }
    /// Шум комнаты и самый громкий кусок окна - в журнал, по ним подбирается `kSpeechRms`.
    float floor() const { return floor_ < 0 ? 0 : floor_; }
    float peak() const { return peak_; }

private:
    uint32_t max_ = 0;
    uint32_t heard_ = 0;
    uint32_t quiet_ = 0;
    /// Меньше нуля - шум ещё не измерен.
    float floor_ = -1;
    float peak_ = 0;
    uint8_t loud_ = 0;
    bool spoke_ = false;
};

float rms(const int16_t* samples, size_t count);

/// Окно голоса принадлежит сессии связи, в которой сервер его открыл: запись после переподключения не отправляется - в новой сессии окна нет, и сервер закрыл бы её.
bool sameSession(uint32_t window, uint32_t now);

/// Шапка WAV, PCM 16 бит моно, перед `samples` отсчётами.
void wavHeader(uint8_t out[44], uint32_t samples, uint32_t rate);

}  // namespace sima
