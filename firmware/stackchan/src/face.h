// Лицо на экране CoreS3: кадры аватара Симы из face/ и надпись поверх них.
#pragma once

#include <Arduino.h>

#include "behavior.h"
#include "motion.h"

namespace face {

void begin();
void show(const sima::Look& look, uint32_t nowMs);
void talk(uint32_t chars, uint32_t nowMs);
void speak(uint32_t ms, uint32_t nowMs);
/// Голос оборван: рот закрыт, лицо может слушать.
void hush();
/// `own` - реакция на касание этого тела: только она будит погашенный экран.
void react(sima::Face face, uint32_t ms, uint32_t nowMs, bool look, bool own);
/// true один раз, когда короткая реакция лица кончилась.
bool reactionOver(uint32_t nowMs);
/// Сколько сообщений Симы владелец не видел: пока их больше нуля, у лица бейдж, кроме погашенного экрана. Приветствие сервера обнуляет, ноль при подключении сервер не шлёт.
void unread(uint32_t count);
/// Пустая строка убирает надпись. Пока надпись видна, погашенный экран светится еле-еле, чтобы её можно было прочесть.
void caption(const String& text, bool error);
/// Строки надписи читаются прямо, как бы ни лежало тело; лицо не поворачивается.
void turn(sima::TextTurn turn);
void tick(uint32_t nowMs);
/// Пришло событие: следующая перерисовка напишет в Serial, сколько от него прошло до готовой картинки.
void mark(uint32_t atMs);

}  // namespace face
