// Позы и реакции сервера в рисунки аватара, свет и жесты.
#include "behavior.h"

namespace sima {

namespace {

/// У CoreS3 яркость - напряжение подсветки: M5GFX переводит 1-255 в 2,5-3,3 В шагом 0,1 В на каждые 32 единицы, а глаз видит разницу только в нижней части. Всё выше примерно 100 выглядит почти полной яркостью, поэтому тусклые ступени стоят у самого низа шкалы.
const uint8_t kScreenFull = 255;
const uint8_t kScreenSoft = 96;
const uint8_t kScreenDim = 1;
const uint8_t kScreenLow = 32;
const uint8_t kScreenAway = 32;
const uint8_t kScreenOffline = 32;
const uint32_t kRestAfterMs = 5 * 60 * 1000;
const uint32_t kWakeMs = 30 * 1000;

uint8_t screenFor(Light light) {
    switch (light) {
        case Light::Soft: return kScreenSoft;
        case Light::Low: return kScreenLow;
        case Light::Dim: return kScreenDim;
        case Light::Off: return 0;
        default: return kScreenFull;
    }
}

Look base(Pose pose) {
    Look l;
    switch (pose) {
        case Pose::Thinking:
            l.led = {0, 6, 24};
            l.ledBreath = true;
            l.gesture = Gesture::Ponder;
            l.idle = true;
            break;
        case Pose::Working:
            l.led = {0, 14, 14};
            l.gesture = Gesture::Focus;
            l.idle = true;
            break;
        case Pose::Talking:
            l.led = {12, 12, 10};
            l.gesture = Gesture::Bob;
            l.idle = true;
            break;
        case Pose::Done:
            l.led = {0, 22, 4};
            l.ledForMs = 10000;
            l.gesture = Gesture::Nod;
            break;
        case Pose::Trouble:
            l.led = {22, 10, 0};
            l.gesture = Gesture::Droop;
            break;
        case Pose::Tired:
            l.gesture = Gesture::Slump;
            break;
        case Pose::Asleep:
        case Pose::Dreaming:
            l.gesture = Gesture::Rest;
            l.torque = false;
            l.lively = false;
            break;
        case Pose::Urgent:
            l.gesture = Gesture::Reach;
            l.idle = true;
            break;
        case Pose::Asking:
            l.gesture = Gesture::Attend;
            l.idle = true;
            break;
        case Pose::Note:
            l.gesture = Gesture::Regard;
            l.idle = true;
            break;
        default:
            l.gesture = Gesture::Home;
            l.idle = true;
            break;
    }
    return l;
}

}  // namespace

Face faceFor(Pose pose) {
    switch (pose) {
        case Pose::Bored: return Face::Hunger2;
        case Pose::Impatient: return Face::Hunger3;
        case Pose::Thinking: return Face::Think;
        case Pose::Working: return Face::Cooking;
        case Pose::Talking: return Face::Talk;
        case Pose::Done: return Face::Served;
        case Pose::Trouble: return Face::Frown;
        case Pose::Tired: return Face::Tired;
        case Pose::Asleep: return Face::Sleep;
        case Pose::Dreaming: return Face::Dream;
        case Pose::Urgent: return Face::Reach;
        case Pose::Asking: return Face::Ask;
        case Pose::Note: return Face::Note;
        default: return Face::Hunger1;
    }
}

bool faceChanges(Pose was, Light wasLight, Pose now, Light nowLight) {
    return now != was || nowLight != wasLight;
}

Look lookFor(Pose pose, Light light, const Surroundings& around) {
    Look l = base(around.online ? pose : Pose::Asleep);
    l.face = around.online ? faceFor(pose) : Face::Sleep;
    l.screen = screenFor(light);
    if (!around.online) {
        l.screen = around.resting ? 0 : kScreenOffline;
        l.animate = false;
    } else if (light == Light::Dim) {
        l.idle = false;
        l.torque = false;
    }
    if (around.presence == Presence::Away) {
        l.face = Face::Sleep;
        if (l.screen > kScreenAway) l.screen = kScreenAway;
        l.led = {};
        l.ledBreath = false;
        l.gesture = Gesture::None;
        l.idle = false;
        l.lively = false;
        l.animate = false;
    }
    if (around.online && light == Light::Off) {
        l.screen = 0;
        l.led = {};
        l.ledBreath = false;
        l.gesture = Gesture::None;
        l.idle = false;
        l.torque = false;
        l.lively = false;
        l.animate = false;
    }
    return l;
}

Surroundings surroundings(Presence presence, bool online, bool restedOffline, const BedTime& bed, uint32_t epoch) {
    return {presence, online, restedOffline || bed.inBed(online, epoch)};
}

bool OfflineRest::resting(bool online, uint32_t nowMs) {
    if (online) {
        lost_ = false;
        return false;
    }
    if (!lost_) {
        lost_ = true;
        lostAt_ = nowMs;
    }
    if (woke_ && nowMs - wokeAt_ < kWakeMs) return false;
    woke_ = false;
    return nowMs - lostAt_ >= kRestAfterMs;
}

void OfflineRest::touched(uint32_t nowMs) {
    woke_ = true;
    wokeAt_ = nowMs;
}

bool reactionFor(Reaction reaction, Reacting& out) {
    switch (reaction) {
        case Reaction::Listening: out = {Face::Listen, 2500, Gesture::Nod}; return true;
        case Reaction::Startled: out = {Face::Poke, 1500, Gesture::Recoil}; return true;
        case Reaction::Pleased: out = {Face::Pleased, 3000, Gesture::Lean}; return true;
        case Reaction::Indignant: out = {Face::Huff, 1800, Gesture::Avert}; return true;
        case Reaction::Noticed: out = {Face::Hunger1, 2500, Gesture::Regard, true}; return true;
        case Reaction::Dizzy: out = {Face::Dizzy, 5000, Gesture::None}; return true;
        case Reaction::Upturned: out = {Face::Upturned, 5000, Gesture::None}; return true;
        case Reaction::FellForward: out = {Face::Fellforward, 5000, Gesture::None}; return true;
        case Reaction::FellBack: out = {Face::Fellback, 5000, Gesture::None}; return true;
        case Reaction::FellLeft: out = {Face::Fellleft, 5000, Gesture::None}; return true;
        case Reaction::FellRight: out = {Face::Fellright, 5000, Gesture::None}; return true;
        case Reaction::Calmed: out = {Face::Calm, 3000, Gesture::None}; return true;
        default: return false;
    }
}

uint8_t screenNow(uint8_t level, bool caption, bool ownReaction) {
    uint8_t want = level;
    if (caption && want < kScreenPeek) want = kScreenPeek;
    if (ownReaction && want < kScreenDim) want = kScreenDim;
    return want;
}

bool movesHead(const Look& look) {
    return look.torque && look.lively;
}

}  // namespace sima
