// Датчик LTR-553 на передней панели: грубый свет в комнате и рука у лица.
#pragma once

#include <cstdint>

#include "events.h"

namespace sima {

/// Люксы по двум каналам при выдержке 100 мс и усилении `gain`, формула из описания LTR-553. Засвеченный канал - верх диапазона этого усиления.
float luxOf(uint16_t ch0, uint16_t ch1, uint8_t gain);

/// Свет своего экрана в датчике по ступеням яркости, которые тело ставит. Ступени у CoreS3 - напряжение подсветки, свет от них не линеен, поэтому каждая меряется отдельно. Свет экрана не бывает больше `kGlowMax`: завышенный замер не уводит комнату в вечную темноту.
class ScreenGlow {
public:
    static constexpr uint8_t kLevels[] = {1, 32, 96, 255};
    static constexpr float kGlowMax = 40.0f;

    /// Замер при старте: без экрана до и после и на каждой ступени. Если без экрана свет поменялся, комната менялась во время замера, и замер не принимается.
    bool calibrate(float darkBefore, const float (&lit)[4], float darkAfter);
    /// Экран сам погас со ступени `from`: разница замеров до и после - свет этой ступени.
    void dimmed(uint8_t from, float before, float after);
    /// Свет экрана на яркости `level`: между измеренными ступенями - по прямой, ниже первой - до нуля.
    float at(uint8_t level) const;
    float room(float measured, uint8_t level) const;

private:
    float glow_[4] = {};
};

/// Уровень света из люксов. Границы уровней с запасом, а новый уровень засчитывается, только продержавшись: тень руки и свет своего экрана его не качают.
class RoomLight {
public:
    /// true - уровень сменился, его пора сказать серверу. Первый замер засчитывается сразу.
    bool feed(float lux, uint32_t nowMs);
    Room level() const { return level_; }

private:
    Room level_ = Room::Unknown;
    Room seen_ = Room::Unknown;
    uint32_t since_ = 0;
};

/// Рука у лица по отражённому свету датчика. Отражение выше пустого фона держится немного - одно «рядом»; снова - только когда перед датчиком снова пусто какое-то время. Предмет, оставленный перед телом, срабатывает раз и молчит, пока его не уберут; засветка солнцем не в счёт.
class HandNear {
public:
    bool feed(uint16_t ps, bool saturated, uint32_t nowMs);

private:
    bool started_ = false;
    uint16_t floor_ = 0;
    bool near_ = false;
    bool far_ = false;
    uint32_t nearSince_ = 0;
    uint32_t farSince_ = 0;
    bool armed_ = false;
    bool fired_ = false;
    uint32_t firedAt_ = 0;
};

}  // namespace sima
