// Связь с сервером Симы: Wi-Fi, WSS с закреплённым отпечатком и переподключение в отдельной задаче.
#pragma once

#include <Arduino.h>

#include "captions.h"
#include "config.h"
#include "events.h"
#include "settings.h"

/// Событие из задачи связи. Текст и звук лежат в PSRAM, а не в элементе очереди: внутренняя память нужна mbedTLS.
struct Incoming {
    sima::Event::Kind kind;
    sima::Pose pose;
    sima::Light light;
    sima::Reaction reaction;
    uint16_t chars;
    bool yields;
    /// Фраза реакции или подпись реплики, nullptr - текста нет.
    char* text;
    /// WAV реплики, nullptr - звука нет.
    uint8_t* sound;
    uint32_t soundLen;
    /// Для `Sleep`: часы сервера и окна сна в PSRAM; освобождает `dispose`.
    uint32_t clock;
    sima::Window* windows;
    uint8_t windowCount;
    /// Для `Listen`: сколько секунд можно записывать и номер сессии связи, открывшей окно.
    uint32_t seconds;
    uint32_t session;
    /// Для `Unread`: сколько сообщений Симы владелец не видел.
    uint32_t count;
    /// Когда кадр события разобран: от этого мгновения меряется задержка до картинки на экране.
    uint32_t atMs;
};

/// Кто достал событие из очереди, тот освобождает его текст и звук; звук можно забрать раньше, обнулив `sound`.
void dispose(Incoming& in);

namespace uplink {

void begin(const Settings& settings);
bool next(Incoming& out);
sima::Link state();
/// Касание уходит серверу, только пока связь есть: старое касание после переподключения ничего не значит.
void touch(sima::Touch touch);
/// Свет в комнате уходит серверу при смене и заново после каждого подключения: сервер не помнит его между сессиями.
void room(sima::Room room);
/// Запись окна голоса: WAV в PSRAM переходит задаче связи и освобождается ею; nullptr - речи не было. Уходит только в сессию `session`, открывшую окно: без связи или после переподключения запись пропадает.
void speech(uint8_t* wav, uint32_t len, uint32_t session);

}  // namespace uplink
