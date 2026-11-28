// Как тело показывает позу и свет от сервера: рисунок, яркость, свет и жест, с поправкой на связь и отсутствие владельца.
#pragma once

#include <cstdint>

#include "bedtime.h"
#include "events.h"
#include "radar.h"

namespace sima {

/// Рисунки аватара из клиента на маке; кадры к ним - в face/, имена совпадают с `POSES` в tools/face.mjs.
enum class Face : uint8_t {
    Hunger1,
    Hunger2,
    Hunger3,
    Think,
    Cooking,
    Talk,
    Served,
    Frown,
    Tired,
    Sleep,
    Listen,
    Poke,
    Reach,
    Ask,
    Pleased,
    Huff,
    Dizzy,
    Upturned,
    Fellforward,
    Fellback,
    Fellleft,
    Fellright,
    Calm,
    Dream,
    Note
};

/// Жесты состояний и жесты реакций; после жеста реакции голова возвращается к жесту состояния.
enum class Gesture : uint8_t { None, Home, Nod, Ponder, Focus, Bob, Droop, Slump, Rest, Reach, Attend, Lean, Recoil, Avert, Regard };

struct Rgb {
    uint8_t r = 0, g = 0, b = 0;
};

struct Look {
    Face face = Face::Hunger1;
    uint8_t screen = 0;
    Rgb led;
    bool ledBreath = false;
    /// Свет гаснет сам через это время, 0 - горит, пока длится поза.
    uint32_t ledForMs = 0;
    /// Жест играется один раз при входе в позу.
    Gesture gesture = Gesture::None;
    /// Редкие мелкие повторы жеста, пока длится поза.
    bool idle = false;
    bool torque = true;
    /// false - лицо замерло: не моргает и не отвлекается на то, как владелец пишет.
    bool lively = true;
    /// Покачивание фигуры и мелкие анимации клиента. Во сне они идут, а без связи, без владельца и в темноте стоят.
    bool animate = true;
};

/// Чего сервер не знает: есть ли связь и видит ли радар владельца; `resting` - экран погашен: связи давно нет или без неё идёт окно сна.
struct Surroundings {
    Presence presence = Presence::Unknown;
    bool online = true;
    bool resting = false;
};

/// Долго без сервера экран гаснет, как ночью, чтобы не светить до утра; касание будит его на время. В окне сна от сервера касание не будит, и это не здесь: окна смотрит `surroundings`.
class OfflineRest {
public:
    bool resting(bool online, uint32_t nowMs);
    void touched(uint32_t nowMs);

private:
    bool lost_ = false;
    uint32_t lostAt_ = 0;
    bool woke_ = false;
    uint32_t wokeAt_ = 0;
};

/// Окружение тела: со связью ночью лицо ведёт сервер, а без связи экран гаснет по отдыху после обрыва или по окну сна на часах тела.
Surroundings surroundings(Presence presence, bool online, bool restedOffline, const BedTime& bed, uint32_t epoch);

/// Тело - мягкий сигнал: свет тусклый и без мигания, при погашенном экране и без владельца оно не двигается и не светит.
Look lookFor(Pose pose, Light light, const Surroundings& around);

/// Рисунок позы; поза, которой прошивка не знает, рисуется ожиданием.
Face faceFor(Pose pose);

/// Событие лица меняет вид. Незнакомая поза сервера рисуется запасной, а свет применяется всегда: прошивка старше сервера не застывает в прежней позе.
bool faceChanges(Pose was, Light wasLight, Pose now, Light nowLight);

/// Реакция поверх позы: рисунок, сколько держится и чем отвечает голова.
struct Reacting {
    Face face = Face::Poke;
    uint32_t ms = 0;
    Gesture gesture = Gesture::None;
    /// Глаза на владельца всю реакцию, даже на замершем лице.
    bool look = false;
};

/// false - реакции, которой прошивка не знает: её не рисовать.
bool reactionFor(Reaction reaction, Reacting& out);

/// Яркость, пока на экране надпись: её надо прочесть и на погашенном экране.
constexpr uint8_t kScreenPeek = 96;

/// Яркость экрана сейчас. Надпись видна даже на погашенном экране. Реакция на своё касание будит погашенный экран не ярче ночной ступени, а реакция, пришедшая с другого тела, ночью экран не зажигает.
uint8_t screenNow(uint8_t level, bool caption, bool ownReaction);

/// Отвечает ли голова на реакцию: ночью, во сне, без владельца и без тока на моторах она стоит.
bool movesHead(const Look& look);

}  // namespace sima
