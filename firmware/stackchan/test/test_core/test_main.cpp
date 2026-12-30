// Проверки ядра без железа: ключ, события, кадры, радары, касания, поведение, лицо и надписи.
#include <unity.h>

#include <cctype>
#include <cstring>
#include <string>
#include <vector>

#include "battery.h"
#include "badge.h"
#include "bedtime.h"
#include "behavior.h"
#include "captions.h"
#include "events.h"
#include "gestures.h"
#include "hearing.h"
#include "mien.h"
#include "motion.h"
#include "pairing.h"
#include "radar.h"
#include "room.h"
#include "servo.h"
#include "sound.h"
#include "touch.h"
#include "ws.h"

using namespace sima;

void setUp() {}
void tearDown() {}

static std::string keyFor(const std::string& json) {
    std::string b64 = ws::base64(reinterpret_cast<const uint8_t*>(json.data()), json.size());
    for (char& c : b64) {
        if (c == '+') c = '-';
        if (c == '/') c = '_';
    }
    while (!b64.empty() && b64.back() == '=') b64.pop_back();
    return "serafima:" + b64;
}

static const char kPrint[] =
    "AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67:89";

void test_pairing_key_from_server_parses() {
    std::string json = std::string("{\"url\":\"wss://192.168.31.187:7878/ws\",\"fingerprint\":\"") + kPrint +
                       "\",\"token\":\"t0k\",\"role\":\"body\"}";
    Pairing p;
    std::string error;
    TEST_ASSERT_TRUE(parsePairing("  " + keyFor(json) + "\n", p, error));
    TEST_ASSERT_EQUAL_STRING("wss://192.168.31.187:7878/ws", p.url.c_str());
    TEST_ASSERT_EQUAL_STRING("t0k", p.token.c_str());
    Endpoint e;
    TEST_ASSERT_TRUE(parseEndpoint(p.url, e));
    TEST_ASSERT_EQUAL_STRING("192.168.31.187", e.host.c_str());
    TEST_ASSERT_EQUAL_UINT16(7878, e.port);
    TEST_ASSERT_EQUAL_STRING("/ws", e.path.c_str());
}

void test_pairing_refuses_garbage_and_missing_pin() {
    Pairing p;
    std::string error;
    TEST_ASSERT_FALSE(parsePairing("wss://pi:7878/ws", p, error));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("serafima:"));
    TEST_ASSERT_FALSE(parsePairing("serafima:%%%", p, error));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("повреждён"));
    TEST_ASSERT_FALSE(parsePairing(keyFor("{\"url\":\"wss://pi:7878/ws\",\"token\":\"t\",\"role\":\"body\"}"), p, error));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("отпечатка"));
    TEST_ASSERT_FALSE(parsePairing(keyFor(std::string("{\"url\":\"ws://pi/ws\",\"fingerprint\":\"") + kPrint +
                                          "\",\"token\":\"t\",\"role\":\"body\"}"),
                                   p, error));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("wss://"));
}

void test_pairing_refuses_the_app_key() {
    Pairing p;
    std::string error;
    std::string app = std::string("{\"url\":\"wss://pi:7878/ws\",\"fingerprint\":\"") + kPrint + "\",\"token\":\"t\"";
    TEST_ASSERT_FALSE(parsePairing(keyFor(app + "}"), p, error));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("ключ приложения"));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, error.find("serafima-stackchan-pair"));
    TEST_ASSERT_TRUE(p.token.empty());
    TEST_ASSERT_FALSE(parsePairing(keyFor(app + ",\"role\":\"app\"}"), p, error));
    TEST_ASSERT_FALSE(parsePairing(keyFor(app + ",\"role\":7}"), p, error));
    TEST_ASSERT_TRUE(parsePairing(keyFor(app + ",\"role\":\"body\"}"), p, error));
}

void test_fingerprint_ignores_format() {
    uint8_t a[32], b[32];
    TEST_ASSERT_TRUE(parseFingerprint(kPrint, a));
    std::string bare;
    for (char c : std::string(kPrint)) {
        if (c != ':') bare.push_back(static_cast<char>(std::tolower(c)));
    }
    TEST_ASSERT_TRUE(parseFingerprint(bare, b));
    TEST_ASSERT_EQUAL_MEMORY(a, b, 32);
    TEST_ASSERT_FALSE(parseFingerprint("AB:CD", a));
    TEST_ASSERT_FALSE(parseFingerprint(std::string(kPrint) + ":00", a));
}

void test_endpoint_defaults_and_errors() {
    Endpoint e;
    TEST_ASSERT_TRUE(parseEndpoint("wss://raspberrypi.local", e));
    TEST_ASSERT_EQUAL_UINT16(443, e.port);
    TEST_ASSERT_EQUAL_STRING("/", e.path.c_str());
    TEST_ASSERT_FALSE(parseEndpoint("wss://pi:99999/ws", e));
    TEST_ASSERT_FALSE(parseEndpoint("wss://:7878/ws", e));
}

void test_events_from_protocol() {
    Event ev;
    const char face[] = R"({"type":"face","pose":"impatient","light":"soft"})";
    TEST_ASSERT_TRUE(parseEvent(face, strlen(face), strlen(face), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Face, ev.kind);
    TEST_ASSERT_EQUAL(Pose::Impatient, ev.pose);
    TEST_ASSERT_EQUAL(Light::Soft, ev.light);

    const char asking[] = R"({"type":"face","pose":"asking","light":"off"})";
    TEST_ASSERT_TRUE(parseEvent(asking, strlen(asking), strlen(asking), ev));
    TEST_ASSERT_EQUAL(Pose::Asking, ev.pose);
    TEST_ASSERT_EQUAL(Light::Off, ev.light);

    const char hello[] = R"({"type":"hello","version":2,"persona":{"id":"serafima","name":"Сима"}})";
    TEST_ASSERT_TRUE(parseEvent(hello, strlen(hello), strlen(hello), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Hello, ev.kind);
    TEST_ASSERT_EQUAL_STRING("Сима", ev.persona.c_str());

    const char future[] = R"({"type":"face","pose":"dancing","light":"strobe"})";
    TEST_ASSERT_TRUE(parseEvent(future, strlen(future), strlen(future), ev));
    TEST_ASSERT_EQUAL(Pose::Unknown, ev.pose);
    TEST_ASSERT_EQUAL(Light::Unknown, ev.light);

    TEST_ASSERT_FALSE(parseEvent("{oops", 5, 5, ev));
}

void test_reactions_come_with_a_phrase_or_without() {
    Event ev;
    const char poked[] = R"({"type":"react","reaction":"startled","text":"Ай! Я же работаю!"})";
    TEST_ASSERT_TRUE(parseEvent(poked, strlen(poked), strlen(poked), ev));
    TEST_ASSERT_EQUAL(Event::Kind::React, ev.kind);
    TEST_ASSERT_EQUAL(Reaction::Startled, ev.reaction);
    TEST_ASSERT_EQUAL_STRING("Ай! Я же работаю!", ev.text.c_str());

    const char listening[] = R"({"type":"react","reaction":"listening"})";
    TEST_ASSERT_TRUE(parseEvent(listening, strlen(listening), strlen(listening), ev));
    TEST_ASSERT_EQUAL(Reaction::Listening, ev.reaction);
    TEST_ASSERT_TRUE(ev.text.empty());

    const char future[] = R"({"type":"react","reaction":"sneeze"})";
    TEST_ASSERT_TRUE(parseEvent(future, strlen(future), strlen(future), ev));
    TEST_ASSERT_EQUAL(Reaction::Unknown, ev.reaction);
    Reacting r;
    TEST_ASSERT_FALSE(reactionFor(ev.reaction, r));

    TEST_ASSERT_TRUE(reactionFor(Reaction::Listening, r));
    TEST_ASSERT_EQUAL(Face::Listen, r.face);
    TEST_ASSERT_EQUAL(Gesture::Nod, r.gesture);
    TEST_ASSERT_TRUE(reactionFor(Reaction::Startled, r));
    TEST_ASSERT_EQUAL(Face::Poke, r.face);
    TEST_ASSERT_EQUAL_UINT32(1500, r.ms);
    TEST_ASSERT_TRUE(reactionFor(Reaction::Pleased, r));
    TEST_ASSERT_EQUAL(Face::Pleased, r.face);
    TEST_ASSERT_TRUE(reactionFor(Reaction::Indignant, r));
    TEST_ASSERT_EQUAL(Face::Huff, r.face);
    TEST_ASSERT_FALSE(r.look);

    const char noticed[] = R"({"type":"react","reaction":"noticed"})";
    TEST_ASSERT_TRUE(parseEvent(noticed, strlen(noticed), strlen(noticed), ev));
    TEST_ASSERT_EQUAL(Reaction::Noticed, ev.reaction);
    TEST_ASSERT_TRUE(reactionFor(Reaction::Noticed, r));
    TEST_ASSERT_TRUE(r.look);

    const char* const moved[] = {"dizzy", "upturned", "fell_forward", "fell_back", "fell_left", "fell_right", "calmed"};
    const Face faces[] = {Face::Dizzy, Face::Upturned, Face::Fellforward, Face::Fellback, Face::Fellleft, Face::Fellright, Face::Calm};
    for (size_t i = 0; i < 7; ++i) {
        std::string raw = std::string(R"({"type":"react","reaction":")") + moved[i] + "\"}";
        TEST_ASSERT_TRUE(parseEvent(raw.c_str(), raw.size(), raw.size(), ev));
        TEST_ASSERT_TRUE_MESSAGE(reactionFor(ev.reaction, r), moved[i]);
        TEST_ASSERT_EQUAL(faces[i], r.face);
        TEST_ASSERT_EQUAL(Gesture::None, r.gesture);
    }
}

void test_body_events_carry_no_text() {
    Event ev;
    const char spoke[] = R"({"type":"spoke","chars":70000})";
    TEST_ASSERT_TRUE(parseEvent(spoke, strlen(spoke), strlen(spoke), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Spoke, ev.kind);
    TEST_ASSERT_EQUAL_UINT32(70000, ev.chars);
    TEST_ASSERT_TRUE(ev.text.empty());
}

void test_full_client_events_mean_nothing_to_the_body() {
    Event ev;
    const char say[] = R"({"type":"say","text":"Готово!"})";
    TEST_ASSERT_TRUE(parseEvent(say, strlen(say), strlen(say), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Other, ev.kind);
    const char state[] = R"({"type":"state","mood":"thinking","since":10})";
    TEST_ASSERT_TRUE(parseEvent(state, strlen(state), strlen(state), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Other, ev.kind);
    const char asks[] = R"({"type":"asks","items":[{"id":1,"kind":"owner","text":"Хочу выполнить"}]})";
    TEST_ASSERT_TRUE(parseEvent(asks, strlen(asks), strlen(asks), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Other, ev.kind);
    const char history[] = R"({"type":"history","lines":[)";
    TEST_ASSERT_TRUE(parseEvent(history, strlen(history), 50000, ev));
    TEST_ASSERT_EQUAL(Event::Kind::Other, ev.kind);
    const char longReact[] = R"({"type":"react","reaction":"startled","text":"А)";
    TEST_ASSERT_TRUE(parseEvent(longReact, strlen(longReact), 9000, ev));
    TEST_ASSERT_EQUAL(Event::Kind::Other, ev.kind);
}

void test_the_body_tells_the_server_only_which_touch() {
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"poke"})", touchMessage(Touch::Poke).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"pet"})", touchMessage(Touch::Pet).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"braid"})", touchMessage(Touch::Braid).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"near"})", touchMessage(Touch::Near).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"shake"})", touchMessage(Touch::Shake).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"upturn"})", touchMessage(Touch::Upturn).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"fall_forward"})", touchMessage(Touch::FallForward).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"fall_right"})", touchMessage(Touch::FallRight).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"touch","touch":"settle"})", touchMessage(Touch::Settle).c_str());
    TEST_ASSERT_TRUE(touchMessage(Touch::Braid).size() <= 125);
    TEST_ASSERT_EQUAL_STRING(R"({"type":"room","light":"dark"})", roomMessage(Room::Dark).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"room","light":"dusk"})", roomMessage(Room::Dusk).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"room","light":"bright"})", roomMessage(Room::Bright).c_str());
}

void test_lux_from_both_channels() {
    TEST_ASSERT_EQUAL_FLOAT(0, luxOf(0, 0, 1));
    TEST_ASSERT_FLOAT_WITHIN(0.5f, 1.7743f * 100 + 1.1059f * 20, luxOf(100, 20, 1));
    TEST_ASSERT_FLOAT_WITHIN(0.5f, 4.2785f * 100 - 1.9548f * 100, luxOf(100, 100, 1));
    TEST_ASSERT_EQUAL_FLOAT(0, luxOf(10, 200, 1));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, (1.7743f * 100 + 1.1059f * 20) / 48, luxOf(100, 20, 48));
    TEST_ASSERT_FLOAT_WITHIN(1, 1333, luxOf(0xFFFF, 900, 48));
}

void test_own_screen_light_is_measured_per_step_and_taken_out_of_the_room() {
    ScreenGlow glow;
    TEST_ASSERT_EQUAL_FLOAT(0, glow.at(255));
    const float drifted[4] = {3, 5, 8, 12};
    TEST_ASSERT_FALSE_MESSAGE(glow.calibrate(1, drifted, 6), "в комнате включили свет посреди замера");
    TEST_ASSERT_EQUAL_FLOAT(0, glow.at(255));
    const float lit[4] = {2, 4, 7, 11};
    TEST_ASSERT_TRUE(glow.calibrate(1, lit, 1.2f));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 0.9f, glow.at(1));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 9.9f, glow.at(255));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, (2.9f + 5.9f) / 2, glow.at(64));
    TEST_ASSERT_EQUAL_FLOAT(0, glow.at(0));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 2.1f, glow.room(12, 255));
    TEST_ASSERT_EQUAL_FLOAT(0, glow.room(5, 255));

    glow.dimmed(1, 3.5f, 0.5f);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 3.0f, glow.at(1));
    glow.dimmed(100, 50, 0);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 3.0f, glow.at(1));

    const float blinding[4] = {200, 300, 400, 500};
    TEST_ASSERT_TRUE(glow.calibrate(0, blinding, 0));
    TEST_ASSERT_EQUAL_FLOAT(ScreenGlow::kGlowMax, glow.at(255));
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 60 - ScreenGlow::kGlowMax, glow.room(60, 1));
}

void test_room_light_changes_only_when_it_holds() {
    RoomLight room;
    TEST_ASSERT_TRUE(room.feed(200, 0));
    TEST_ASSERT_EQUAL(Room::Bright, room.level());
    TEST_ASSERT_FALSE(room.feed(1, 1000));
    TEST_ASSERT_FALSE(room.feed(200, 2000));
    TEST_ASSERT_FALSE(room.feed(1, 3000));
    TEST_ASSERT_FALSE(room.feed(1, 12000));
    TEST_ASSERT_EQUAL(Room::Bright, room.level());
    TEST_ASSERT_TRUE(room.feed(1, 13000));
    TEST_ASSERT_EQUAL(Room::Dark, room.level());
    TEST_ASSERT_FALSE(room.feed(6, 30000));
    TEST_ASSERT_FALSE(room.feed(6, 60000));
    TEST_ASSERT_EQUAL(Room::Dark, room.level());
    TEST_ASSERT_FALSE(room.feed(20, 61000));
    TEST_ASSERT_TRUE(room.feed(20, 71000));
    TEST_ASSERT_EQUAL(Room::Dusk, room.level());
    TEST_ASSERT_FALSE(room.feed(45, 90000));
    TEST_ASSERT_FALSE(room.feed(45, 120000));
    TEST_ASSERT_EQUAL(Room::Dusk, room.level());
}

void test_a_hand_near_the_face_is_one_near() {
    HandNear hand;
    uint32_t t = 0;
    for (; t < 2000; t += 100) TEST_ASSERT_FALSE(hand.feed(120, false, t));
    TEST_ASSERT_FALSE(hand.feed(700, false, t));
    TEST_ASSERT_FALSE(hand.feed(120, false, t + 100));
    t += 2000;
    TEST_ASSERT_FALSE(hand.feed(700, false, t));
    TEST_ASSERT_TRUE(hand.feed(700, false, t + 200));
    for (uint32_t k = 300; k < 30000; k += 100) TEST_ASSERT_FALSE(hand.feed(700, false, t + k));
    t += 30000;
    for (uint32_t k = 0; k < 2000; k += 100) TEST_ASSERT_FALSE(hand.feed(120, false, t + k));
    t += 2000;
    TEST_ASSERT_FALSE(hand.feed(700, false, t));
    TEST_ASSERT_TRUE(hand.feed(700, false, t + 200));
    for (uint32_t k = 300; k < 2000; k += 100) TEST_ASSERT_FALSE(hand.feed(120, false, t + k));
    TEST_ASSERT_FALSE(hand.feed(700, false, t + 2000));
    TEST_ASSERT_FALSE(hand.feed(700, false, t + 2300));
}

void test_sun_and_a_thing_left_in_front_do_not_count_as_a_hand() {
    HandNear sun;
    uint32_t t = 0;
    for (; t < 2000; t += 100) sun.feed(120, false, t);
    for (uint32_t k = 0; k < 2000; k += 100) TEST_ASSERT_FALSE(sun.feed(2047, true, t + k));

    HandNear thing;
    for (t = 0; t < 60000; t += 100) TEST_ASSERT_FALSE(thing.feed(900, false, t));
    for (uint32_t k = 0; k < 2000; k += 100) TEST_ASSERT_FALSE(thing.feed(130, false, t + k));
    t += 2000;
    thing.feed(800, false, t);
    TEST_ASSERT_TRUE(thing.feed(800, false, t + 200));
}

static bool settleUpright(Motion& m, uint32_t& t, Touch* told = nullptr) {
    Touch out;
    bool any = false;
    for (uint32_t end = t + 2000; t < end; t += 50) {
        if (!m.feed(0, 1, 0, t, out)) continue;
        any = true;
        if (told) *told = out;
    }
    return any;
}

void test_three_jolts_in_a_second_are_a_shake() {
    Motion m;
    uint32_t t = 0;
    TEST_ASSERT_FALSE(settleUpright(m, t));
    Touch out = Touch::Poke;
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(-1.0f, 1, 0, t + 150, out));
    TEST_ASSERT_TRUE(m.feed(2.0f, 1, 0, t + 300, out));
    TEST_ASSERT_EQUAL(Touch::Shake, out);
    TEST_ASSERT_FALSE(m.feed(-1.0f, 1, 0, t + 450, out));
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t + 600, out));
    TEST_ASSERT_FALSE(m.feed(-1.0f, 1, 0, t + 750, out));
    t += 800;

    TEST_ASSERT_FALSE(settleUpright(m, t));
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(-1.0f, 1, 0, t + 700, out));
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t + 1400, out));
    t += 1500;

    TEST_ASSERT_FALSE(settleUpright(m, t));
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t, out));
    m.quiet();
    TEST_ASSERT_FALSE(m.feed(-1.0f, 1, 0, t + 150, out));
    TEST_ASSERT_FALSE(m.feed(2.0f, 1, 0, t + 300, out));
}

void test_turned_over_and_fallen_are_told_once_and_standing_again_settles() {
    Motion m;
    uint32_t t = 0;
    Touch out = Touch::Poke;
    TEST_ASSERT_FALSE(settleUpright(m, t));
    TEST_ASSERT_FALSE(m.feed(0, -1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(0, -1, 0, t + 200, out));
    TEST_ASSERT_TRUE(m.feed(0, -1, 0, t + 350, out));
    TEST_ASSERT_EQUAL(Touch::Upturn, out);
    for (uint32_t k = 400; k < 3000; k += 50) TEST_ASSERT_FALSE(m.feed(0, -1, 0, t + k, out));
    t += 3000;
    TEST_ASSERT_FALSE(m.feed(0, 1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(0, 1, 0, t + 500, out));
    TEST_ASSERT_TRUE(m.feed(0, 1, 0, t + 1000, out));
    TEST_ASSERT_EQUAL(Touch::Settle, out);
    t += 1100;

    struct {
        float x, z;
        Touch want;
    } falls[] = {{0, -1, Touch::FallForward}, {0, 1, Touch::FallBack}, {1, 0, Touch::FallLeft}, {-1, 0, Touch::FallRight}};
    for (auto& f : falls) {
        TEST_ASSERT_FALSE(m.feed(f.x, 0, f.z, t, out));
        TEST_ASSERT_TRUE(m.feed(f.x, 0, f.z, t + 300, out));
        TEST_ASSERT_EQUAL(f.want, out);
        t += 400;
        Touch settled = Touch::Poke;
        TEST_ASSERT_TRUE(settleUpright(m, t, &settled));
        TEST_ASSERT_EQUAL(Touch::Settle, settled);
    }

    TEST_ASSERT_FALSE(m.feed(0, -1.6f, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(0, -1.6f, 0, t + 400, out));
}

void test_up_is_not_learned_lying_down() {
    Motion m;
    Touch out = Touch::Poke;
    uint32_t t = 0;
    for (; t < 2000; t += 50) TEST_ASSERT_FALSE(m.feed(1, 0, 0, t, out));
    for (uint32_t end = t + 2000; t < end; t += 50) TEST_ASSERT_FALSE(m.feed(0, -1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(0, 1, 0, t, out));
    TEST_ASSERT_TRUE(m.feed(0, 1, 0, t + 300, out));
    TEST_ASSERT_EQUAL_MESSAGE(Touch::Upturn, out, "включили лёжа, поставили - так и стоит, а не вверх ногами");
}

void test_up_is_learned_from_how_the_body_stands() {
    Motion m;
    Touch out = Touch::Poke;
    uint32_t t = 0;
    for (; t < 2000; t += 50) TEST_ASSERT_FALSE(m.feed(0, -1, 0, t, out));
    TEST_ASSERT_FALSE(m.feed(0, 1, 0, t, out));
    TEST_ASSERT_TRUE(m.feed(0, 1, 0, t + 300, out));
    TEST_ASSERT_EQUAL(Touch::Upturn, out);
}

void test_screen_touches_find_the_braid() {
    TEST_ASSERT_EQUAL(Touch::Poke, screenTouch(160, 100, false));
    TEST_ASSERT_EQUAL(Touch::Pet, screenTouch(160, 100, true));
    TEST_ASSERT_EQUAL(Touch::Braid, screenTouch(235, 200, false));
    TEST_ASSERT_EQUAL(Touch::Braid, screenTouch(235, 200, true));
    TEST_ASSERT_EQUAL(Touch::Poke, screenTouch(235, 120, false));
    TEST_ASSERT_EQUAL(Touch::Poke, screenTouch(90, 220, false));
}

static uint8_t zones(uint8_t a, uint8_t b, uint8_t c) {
    return static_cast<uint8_t>(a | b << 2 | c << 4);
}

void test_a_stroke_over_the_head_is_one_pet() {
    HeadStroke s;
    TEST_ASSERT_FALSE(s.feed(0));
    TEST_ASSERT_FALSE(s.feed(zones(3, 0, 0)));
    TEST_ASSERT_FALSE(s.feed(zones(3, 1, 0)));
    TEST_ASSERT_TRUE(s.feed(zones(1, 3, 1)));
    TEST_ASSERT_FALSE(s.feed(zones(0, 0, 3)));
    TEST_ASSERT_FALSE_MESSAGE(s.feed(zones(3, 0, 0)), "одно касание - одно поглаживание");
    TEST_ASSERT_FALSE(s.feed(0));

    TEST_ASSERT_FALSE(s.feed(zones(0, 3, 0)));
    for (int i = 0; i < 20; ++i) TEST_ASSERT_FALSE(s.feed(zones(0, 3, 1)));
    TEST_ASSERT_FALSE(s.feed(0));

    TEST_ASSERT_FALSE(s.feed(zones(0, 0, 2)));
    TEST_ASSERT_TRUE(s.feed(zones(2, 0, 0)));
}

void test_text_is_cut_on_a_letter() {
    std::string text = "Ай! Ой";
    TEST_ASSERT_EQUAL(text.size(), fitUtf8(text, 100));
    TEST_ASSERT_EQUAL(2u, fitUtf8(text, 3));
    TEST_ASSERT_EQUAL(4u, fitUtf8(text, 4));
    TEST_ASSERT_EQUAL(0u, fitUtf8(text, 1));
}

void test_voice_event_brings_caption_and_sound_size() {
    Event ev;
    const char said[] = R"({"type":"voice","text":"Шеф, горит! Глянь в приложение.","audio":80844})";
    TEST_ASSERT_TRUE(parseEvent(said, strlen(said), strlen(said), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Voice, ev.kind);
    TEST_ASSERT_EQUAL_STRING("Шеф, горит! Глянь в приложение.", ev.text.c_str());
    TEST_ASSERT_EQUAL_UINT32(80844, ev.audio);

    const char mute[] = R"({"type":"voice","text":"Готово, шеф!","audio":0})";
    TEST_ASSERT_TRUE(parseEvent(mute, strlen(mute), strlen(mute), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Voice, ev.kind);
    TEST_ASSERT_EQUAL_UINT32(0, ev.audio);

    const char bare[] = R"({"type":"voice"})";
    TEST_ASSERT_TRUE(parseEvent(bare, strlen(bare), strlen(bare), ev));
    TEST_ASSERT_TRUE(ev.text.empty());
    TEST_ASSERT_EQUAL_UINT32(0, ev.audio);
}

static ws::Header frameOf(uint8_t opcode, uint64_t length, bool fin = true) {
    ws::Header h;
    h.opcode = opcode;
    h.length = length;
    h.fin = fin;
    return h;
}

void test_sound_is_the_next_binary_frame_of_the_promised_size() {
    const size_t max = 512 * 1024;
    uint32_t awaiting = 80844;
    TEST_ASSERT_EQUAL(Intake::Event, intake(frameOf(ws::Pong, 0), awaiting, max));
    TEST_ASSERT_EQUAL_UINT32(80844, awaiting);
    TEST_ASSERT_EQUAL(Intake::Sound, intake(frameOf(ws::Binary, 80844), awaiting, max));
    TEST_ASSERT_EQUAL_UINT32(0, awaiting);
    TEST_ASSERT_EQUAL(Intake::Skip, intake(frameOf(ws::Binary, 80844), awaiting, max));

    awaiting = 100;
    TEST_ASSERT_EQUAL(Intake::Skip, intake(frameOf(ws::Binary, 99), awaiting, max));
    TEST_ASSERT_EQUAL_UINT32(0, awaiting);

    awaiting = 100;
    TEST_ASSERT_EQUAL(Intake::Skip, intake(frameOf(ws::Binary, 100, false), awaiting, max));

    awaiting = 600 * 1024;
    TEST_ASSERT_EQUAL(Intake::Skip, intake(frameOf(ws::Binary, 600 * 1024), awaiting, max));

    awaiting = 100;
    TEST_ASSERT_EQUAL(Intake::Event, intake(frameOf(ws::Text, 40), awaiting, max));
    TEST_ASSERT_EQUAL_UINT32(0, awaiting);
    TEST_ASSERT_EQUAL(Intake::Event, intake(frameOf(ws::Text, 70000), awaiting, max));
}

static std::vector<uint8_t> wavOf(uint32_t rate, uint16_t channels, uint16_t bits, size_t samples) {
    std::vector<uint8_t> w;
    auto u32 = [&w](uint32_t v) { for (int i = 0; i < 4; ++i) w.push_back(static_cast<uint8_t>(v >> (8 * i))); };
    auto u16 = [&w](uint16_t v) { w.push_back(static_cast<uint8_t>(v)); w.push_back(static_cast<uint8_t>(v >> 8)); };
    auto tag = [&w](const char* t) { w.insert(w.end(), t, t + 4); };
    uint32_t data = static_cast<uint32_t>(samples * channels * bits / 8);
    tag("RIFF");
    u32(36 + data);
    tag("WAVE");
    tag("fmt ");
    u32(16);
    u16(1);
    u16(channels);
    u32(rate);
    u32(rate * channels * bits / 8);
    u16(static_cast<uint16_t>(channels * bits / 8));
    u16(bits);
    tag("data");
    u32(data);
    for (uint32_t i = 0; i < data; ++i) w.push_back(static_cast<uint8_t>(i));
    return w;
}

void test_wav_from_the_voice_service_plays() {
    std::vector<uint8_t> w = wavOf(16000, 1, 16, 17600);
    Wav out;
    TEST_ASSERT_TRUE(parseWav(w.data(), w.size(), out));
    TEST_ASSERT_EQUAL_UINT32(16000, out.rate);
    TEST_ASSERT_EQUAL(17600u, out.count);
    TEST_ASSERT_EQUAL_UINT32(1100, out.ms);
    TEST_ASSERT_EQUAL_PTR(w.data() + 44, out.samples);

    TEST_ASSERT_TRUE(parseWav(w.data(), w.size() - 100, out));
    TEST_ASSERT_EQUAL(17550u, out.count);
}

void test_wav_that_the_speaker_cannot_play_is_refused() {
    Wav out;
    std::vector<uint8_t> stereo = wavOf(16000, 2, 16, 100);
    TEST_ASSERT_FALSE(parseWav(stereo.data(), stereo.size(), out));
    std::vector<uint8_t> bytes = wavOf(16000, 1, 8, 100);
    TEST_ASSERT_FALSE(parseWav(bytes.data(), bytes.size(), out));
    std::vector<uint8_t> slow = wavOf(100, 1, 16, 100);
    TEST_ASSERT_FALSE(parseWav(slow.data(), slow.size(), out));
    std::vector<uint8_t> empty = wavOf(16000, 1, 16, 0);
    TEST_ASSERT_FALSE(parseWav(empty.data(), empty.size(), out));
    std::vector<uint8_t> cut = wavOf(16000, 1, 16, 100);
    TEST_ASSERT_FALSE(parseWav(cut.data(), 30, out));
    std::vector<uint8_t> junk(200, 0x55);
    TEST_ASSERT_FALSE(parseWav(junk.data(), junk.size(), out));
    std::vector<uint8_t> huge = wavOf(16000, 1, 16, 100);
    huge[16] = 0xFF;
    huge[17] = 0xFF;
    huge[18] = 0xFF;
    huge[19] = 0xFF;
    TEST_ASSERT_FALSE(parseWav(huge.data(), huge.size(), out));
}

void test_mouth_moves_while_the_voice_sounds_over_any_face() {
    Mien mien;
    mien.settle(Face::Sleep, false, 0);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(10).face);
    mien.speak(1100, 100);
    int open = 0;
    for (uint32_t t = 100; t < 1200; t += 10) {
        Frame f = mien.at(t);
        TEST_ASSERT_EQUAL(Face::Talk, f.face);
        open += f.mouth;
    }
    TEST_ASSERT_TRUE(open > 30 && open < 80);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(1300).face);
    TEST_ASSERT_FALSE(mien.at(1300).mouth);

    mien.settle(Face::Served, true, 2000);
    mien.speak(3000, 2000);
    mien.react(Face::Listen, 2500, 2500);
    TEST_ASSERT_EQUAL(Face::Talk, mien.at(2600).face);
    mien.settle(Face::Think, true, 3000);
    TEST_ASSERT_EQUAL(Face::Talk, mien.at(3100).face);
    TEST_ASSERT_EQUAL(Face::Think, mien.at(5100).face);

    mien.speak(3000, 6000);
    mien.react(Face::Pleased, 2500, 6100);
    TEST_ASSERT_EQUAL(Face::Pleased, mien.at(6200).face);
    TEST_ASSERT_EQUAL(Face::Talk, mien.at(8700).face);
}

void test_a_touch_does_not_cut_into_a_sounding_line() {
    Speaking s;
    TEST_ASSERT_TRUE(s.start(true, 1000, 0));
    TEST_ASSERT_TRUE_MESSAGE(s.start(false, 3000, 500), "реплика состояния обрывает отзыв на касание");
    TEST_ASSERT_FALSE(s.start(true, 1000, 1000));
    TEST_ASSERT_FALSE_MESSAGE(s.start(true, 1000, 3500 + 1999), "и хвост после неё");
    TEST_ASSERT_TRUE(s.start(true, 1000, 3500 + 2000));
    TEST_ASSERT_TRUE(s.start(true, 1000, 3500 + 2100));
    TEST_ASSERT_TRUE(s.start(false, 1000, 3500 + 2200));

    Event ev;
    const char touch[] = R"({"type":"voice","text":"Ай!","audio":30044,"reaction":true})";
    TEST_ASSERT_TRUE(parseEvent(touch, strlen(touch), strlen(touch), ev));
    TEST_ASSERT_TRUE(ev.yields);
    const char said[] = R"({"type":"voice","text":"Горит!","audio":30044})";
    TEST_ASSERT_TRUE(parseEvent(said, strlen(said), strlen(said), ev));
    TEST_ASSERT_FALSE(ev.yields);
}

void test_a_voice_waits_for_its_sound_and_goes_alone_without_it() {
    const size_t max = 512 * 1024;
    VoiceHold v;
    bool late = true;
    TEST_ASSERT_EQUAL(Intake::Skip, v.frame(frameOf(ws::Binary, 100), max, late));
    TEST_ASSERT_FALSE(late);

    v.hold(100);
    TEST_ASSERT_EQUAL(Intake::Event, v.frame(frameOf(ws::Ping, 0), max, late));
    TEST_ASSERT_FALSE(late);
    TEST_ASSERT_TRUE(v.held());
    TEST_ASSERT_EQUAL(Intake::Sound, v.frame(frameOf(ws::Binary, 100), max, late));
    TEST_ASSERT_FALSE(late);
    TEST_ASSERT_TRUE(v.held());
    v.done();
    TEST_ASSERT_FALSE(v.held());

    v.hold(100);
    TEST_ASSERT_EQUAL(Intake::Event, v.frame(frameOf(ws::Text, 40), max, late));
    TEST_ASSERT_TRUE(late);
    TEST_ASSERT_FALSE(v.held());
    TEST_ASSERT_EQUAL(Intake::Event, v.frame(frameOf(ws::Text, 40), max, late));
    TEST_ASSERT_FALSE(late);

    v.hold(100);
    TEST_ASSERT_EQUAL(Intake::Skip, v.frame(frameOf(ws::Binary, 99), max, late));
    TEST_ASSERT_TRUE(late);

    v.hold(100);
    v.reset();
    TEST_ASSERT_FALSE(v.held());
    TEST_ASSERT_EQUAL(Intake::Skip, v.frame(frameOf(ws::Binary, 100), max, late));
    TEST_ASSERT_FALSE(late);
}

void test_ws_upgrade_and_frames() {
    std::string req = ws::upgradeRequest("10.0.0.2", 7878, "/ws", "a b", "dGhlIHNhbXBsZSBub25jZQ==");
    TEST_ASSERT_EQUAL(0u, req.find("GET /ws?token=a%20b HTTP/1.1\r\n"));
    TEST_ASSERT_NOT_EQUAL(std::string::npos, req.find("Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"));
    TEST_ASSERT_EQUAL(req.size() - 4, req.rfind("\r\n\r\n"));

    TEST_ASSERT_EQUAL_INT(101, ws::statusCode("HTTP/1.1 101 Switching Protocols"));
    TEST_ASSERT_EQUAL_INT(401, ws::statusCode("HTTP/1.1 401 Unauthorized"));
    TEST_ASSERT_EQUAL_INT(0, ws::statusCode("SSH-2.0"));

    const uint8_t mask[4] = {1, 2, 3, 4};
    uint8_t out[300];
    const uint8_t hi[] = {'h', 'i'};
    size_t n = ws::encodeFrame(ws::Text, hi, 2, mask, out);
    TEST_ASSERT_EQUAL(8u, n);
    TEST_ASSERT_EQUAL_HEX8(0x81, out[0]);
    TEST_ASSERT_EQUAL_HEX8(0x82, out[1]);
    TEST_ASSERT_EQUAL_HEX8('h' ^ 1, out[6]);

    uint8_t big[200] = {};
    n = ws::encodeFrame(ws::Binary, big, sizeof(big), mask, out);
    TEST_ASSERT_EQUAL(sizeof(big) + 8, n);
    ws::Header h;
    TEST_ASSERT_EQUAL(8u, ws::parseHeader(out, n, h));
    TEST_ASSERT_TRUE(h.masked);
    TEST_ASSERT_EQUAL_UINT64(200, h.length);

    const uint8_t server[] = {0x81, 0x7F, 0, 0, 0, 0, 0, 1, 0, 0};
    TEST_ASSERT_EQUAL(0u, ws::parseHeader(server, 5, h));
    TEST_ASSERT_EQUAL(10u, ws::parseHeader(server, sizeof(server), h));
    TEST_ASSERT_EQUAL_UINT64(65536, h.length);
    TEST_ASSERT_FALSE(h.masked);
}

void test_ld2410_report_frame() {
    const uint8_t frame[] = {0x11, 0xF4, 0xF3, 0xF2, 0xF1, 0x0D, 0x00, 0x02, 0xAA, 0x02, 0x51, 0x00, 0x00,
                             0x00, 0x00, 0x3B, 0x00, 0x00, 0x55, 0x00, 0xF8, 0xF7, 0xF6, 0xF5};
    Ld2410Parser p;
    int done = 0;
    for (uint8_t b : frame) done += p.feed(b);
    TEST_ASSERT_EQUAL(1, done);
    TEST_ASSERT_TRUE(p.target());
    uint8_t empty[sizeof(frame)];
    memcpy(empty, frame, sizeof(frame));
    empty[9] = 0x00;
    for (uint8_t b : empty) p.feed(b);
    TEST_ASSERT_FALSE(p.target());
}

void test_mr24_presence_frame() {
    uint8_t frame[] = {0x53, 0x59, 0x80, 0x01, 0x00, 0x01, 0x01, 0x00, 0x54, 0x43};
    uint8_t sum = 0;
    for (int i = 0; i < 7; ++i) sum = static_cast<uint8_t>(sum + frame[i]);
    frame[7] = sum;
    Mr24Parser p;
    int done = 0;
    for (uint8_t b : frame) done += p.feed(b);
    TEST_ASSERT_EQUAL(1, done);
    TEST_ASSERT_TRUE(p.target());
    frame[7] ^= 0xFF;
    done = 0;
    for (uint8_t b : frame) done += p.feed(b);
    TEST_ASSERT_EQUAL(0, done);
}

void test_presence_needs_long_silence_to_leave() {
    PresenceFilter f(60000, 5000);
    TEST_ASSERT_EQUAL(Presence::Unknown, f.state(0));
    f.seen(false, 1000);
    TEST_ASSERT_EQUAL(Presence::Here, f.state(30000));
    TEST_ASSERT_EQUAL(Presence::Away, f.state(61001));
    f.seen(true, 70000);
    TEST_ASSERT_EQUAL(Presence::Here, f.state(70000));
}

static const Surroundings kHere{Presence::Here, true};

void test_without_radar_the_owner_counts_as_here() {
    PresenceFilter f(60000, 5000);
    TEST_ASSERT_EQUAL(Presence::Unknown, f.state(10u * 3600 * 1000));
    f.touched(100000);
    TEST_ASSERT_EQUAL(Presence::Here, f.state(104000));
    TEST_ASSERT_EQUAL(Presence::Unknown, f.state(200000));
    Look l = lookFor(Pose::Waiting, Light::Full, {f.state(200000), true});
    TEST_ASSERT_EQUAL(Face::Hunger1, l.face);
    TEST_ASSERT_TRUE(l.lively);
    TEST_ASSERT_EQUAL_UINT8(lookFor(Pose::Waiting, Light::Full, kHere).screen, l.screen);

    f.seen(false, 300000);
    TEST_ASSERT_EQUAL(Presence::Away, f.state(400000));
    f.touched(400000);
    TEST_ASSERT_EQUAL(Presence::Here, f.state(404000));
    TEST_ASSERT_EQUAL(Presence::Away, f.state(406000));
}

void test_dark_screen_and_absence_keep_the_body_still() {
    for (int p = 0; p <= static_cast<int>(Pose::Unknown); ++p) {
        Look l = lookFor(static_cast<Pose>(p), Light::Off, kHere);
        TEST_ASSERT_EQUAL(Gesture::None, l.gesture);
        TEST_ASSERT_EQUAL_UINT8(0, l.screen);
        TEST_ASSERT_EQUAL_UINT8(0, l.led.r + l.led.g + l.led.b);
        TEST_ASSERT_FALSE(l.idle);
        TEST_ASSERT_FALSE(l.torque);
        TEST_ASSERT_FALSE(l.lively);
        TEST_ASSERT_FALSE(l.animate);
    }
    Look l = lookFor(Pose::Trouble, Light::Full, {Presence::Away, true});
    TEST_ASSERT_EQUAL(Gesture::None, l.gesture);
    TEST_ASSERT_EQUAL(Face::Sleep, l.face);
    TEST_ASSERT_TRUE(l.screen < lookFor(Pose::Waiting, Light::Full, kHere).screen);
    TEST_ASSERT_FALSE(l.animate);
    TEST_ASSERT_EQUAL_UINT8(0, l.led.r + l.led.g + l.led.b);
}

void test_light_from_the_server_sets_the_screen() {
    uint8_t full = lookFor(Pose::Waiting, Light::Full, kHere).screen;
    uint8_t soft = lookFor(Pose::Bored, Light::Soft, kHere).screen;
    uint8_t dim = lookFor(Pose::Asleep, Light::Dim, kHere).screen;
    TEST_ASSERT_EQUAL_UINT8(255, full);
    TEST_ASSERT_TRUE(dim > 0 && dim < soft && soft < full);
    TEST_ASSERT_EQUAL_UINT8(full, lookFor(Pose::Waiting, Light::Unknown, kHere).screen);

    Event ev;
    const char low[] = R"({"type":"face","pose":"waiting","light":"low"})";
    TEST_ASSERT_TRUE(parseEvent(low, strlen(low), strlen(low), ev));
    TEST_ASSERT_EQUAL(Light::Low, ev.light);
    Look dark = lookFor(Pose::Waiting, Light::Low, kHere);
    TEST_ASSERT_TRUE(dark.screen < soft);
    TEST_ASSERT_TRUE_MESSAGE(dark.torque && dark.idle && dark.lively, "тёмная комната днём - не ночь");
    TEST_ASSERT_TRUE(movesHead(dark));
    TEST_ASSERT_EQUAL(Gesture::Reach, lookFor(Pose::Urgent, Light::Low, kHere).gesture);
}

void test_reactions_light_the_screen_only_for_own_touch_and_not_above_night() {
    TEST_ASSERT_EQUAL_UINT8(0, screenNow(0, false, false));
    TEST_ASSERT_EQUAL_UINT8(kScreenPeek, screenNow(0, true, false));
    TEST_ASSERT_EQUAL_UINT8(1, screenNow(0, false, true));
    TEST_ASSERT_EQUAL_UINT8(kScreenPeek, screenNow(0, true, true));
    TEST_ASSERT_EQUAL_UINT8(255, screenNow(255, false, true));
    TEST_ASSERT_EQUAL_UINT8(1, screenNow(1, false, false));
}

void test_day_looks_are_soft() {
    for (int p = 0; p <= static_cast<int>(Pose::Unknown); ++p) {
        Look l = lookFor(static_cast<Pose>(p), Light::Full, kHere);
        TEST_ASSERT_TRUE(l.led.r <= 32 && l.led.g <= 32 && l.led.b <= 32);
    }
    TEST_ASSERT_EQUAL(Gesture::Nod, lookFor(Pose::Done, Light::Full, kHere).gesture);
    Look asleep = lookFor(Pose::Asleep, Light::Dim, kHere);
    TEST_ASSERT_FALSE(asleep.torque);
    TEST_ASSERT_FALSE(asleep.lively);
    TEST_ASSERT_TRUE(asleep.animate);
    Look offline = lookFor(Pose::Trouble, Light::Full, {Presence::Here, false});
    TEST_ASSERT_EQUAL(Face::Sleep, offline.face);
    TEST_ASSERT_FALSE(offline.animate);
    TEST_ASSERT_FALSE(offline.idle);
    TEST_ASSERT_TRUE_MESSAGE(lookFor(Pose::Waiting, Light::Off, {Presence::Here, false}).screen > 0, "без связи свет не от сервера");
}

void test_a_long_time_offline_the_screen_rests_and_a_touch_wakes_it() {
    OfflineRest r;
    TEST_ASSERT_FALSE(r.resting(false, 1000));
    TEST_ASSERT_FALSE(r.resting(false, 1000 + 5 * 60 * 1000 - 1));
    TEST_ASSERT_TRUE(r.resting(false, 1000 + 5 * 60 * 1000));
    r.touched(400000);
    TEST_ASSERT_FALSE(r.resting(false, 400000));
    TEST_ASSERT_FALSE(r.resting(false, 429999));
    TEST_ASSERT_TRUE(r.resting(false, 430000));
    TEST_ASSERT_FALSE(r.resting(true, 431000));
    TEST_ASSERT_FALSE_MESSAGE(r.resting(false, 432000), "связь вернулась - счёт заново");

    Look resting = lookFor(Pose::Waiting, Light::Full, {Presence::Here, false, true});
    TEST_ASSERT_EQUAL_UINT8(0, resting.screen);
    TEST_ASSERT_TRUE(lookFor(Pose::Waiting, Light::Full, {Presence::Here, false, false}).screen > 0);
    TEST_ASSERT_EQUAL_UINT8(255, lookFor(Pose::Waiting, Light::Full, {Presence::Here, true, true}).screen);
}

void test_poses_draw_like_the_mac_client() {
    const Face drawn[] = {Face::Hunger1, Face::Hunger2, Face::Hunger3, Face::Think, Face::Cooking, Face::Talk,
                          Face::Served,  Face::Frown,   Face::Tired,   Face::Sleep, Face::Dream,   Face::Reach, Face::Ask,
                          Face::Note};
    for (int p = 0; p < static_cast<int>(Pose::Unknown); ++p) {
        TEST_ASSERT_EQUAL(drawn[p], faceFor(static_cast<Pose>(p)));
    }
    TEST_ASSERT_EQUAL(Face::Hunger1, faceFor(Pose::Unknown));
}

void test_dreams_are_sleep_with_a_cloud() {
    Event ev;
    const char raw[] = R"({"type":"face","pose":"dreaming","light":"dim"})";
    TEST_ASSERT_TRUE(parseEvent(raw, strlen(raw), strlen(raw), ev));
    TEST_ASSERT_EQUAL(Pose::Dreaming, ev.pose);
    Look dream = lookFor(Pose::Dreaming, Light::Dim, kHere);
    Look sleep = lookFor(Pose::Asleep, Light::Dim, kHere);
    TEST_ASSERT_EQUAL(Face::Dream, dream.face);
    TEST_ASSERT_EQUAL(sleep.gesture, dream.gesture);
    TEST_ASSERT_EQUAL_UINT8(sleep.screen, dream.screen);
    TEST_ASSERT_FALSE(dream.torque);
    TEST_ASSERT_FALSE(dream.lively);
    TEST_ASSERT_FALSE(movesHead(dream));
}

void test_what_waits_for_the_owner_moves_the_head() {
    Look urgent = lookFor(Pose::Urgent, Light::Full, kHere);
    TEST_ASSERT_EQUAL(Gesture::Reach, urgent.gesture);
    TEST_ASSERT_TRUE(urgent.torque);
    TEST_ASSERT_TRUE(urgent.idle);
    TEST_ASSERT_TRUE(urgent.lively);
    TEST_ASSERT_EQUAL(Gesture::Attend, lookFor(Pose::Asking, Light::Full, kHere).gesture);

    Look night = lookFor(Pose::Urgent, Light::Dim, kHere);
    TEST_ASSERT_EQUAL(Face::Reach, night.face);
    TEST_ASSERT_TRUE(night.screen > 0 && night.screen < lookFor(Pose::Bored, Light::Soft, kHere).screen);
    TEST_ASSERT_FALSE_MESSAGE(night.idle, "ночью жест не повторяется");
    TEST_ASSERT_FALSE_MESSAGE(night.torque, "ночью моторы без тока, как во сне");
}

void test_a_note_glances_at_the_owner_quietly_and_not_at_night() {
    Event ev;
    const char note[] = R"({"type":"face","pose":"note","light":"soft"})";
    TEST_ASSERT_TRUE(parseEvent(note, strlen(note), strlen(note), ev));
    TEST_ASSERT_EQUAL(Pose::Note, ev.pose);
    TEST_ASSERT_EQUAL(Light::Soft, ev.light);

    Look day = lookFor(Pose::Note, Light::Soft, kHere);
    TEST_ASSERT_EQUAL(Face::Note, day.face);
    TEST_ASSERT_EQUAL(Gesture::Regard, day.gesture);
    TEST_ASSERT_TRUE(day.idle);
    TEST_ASSERT_EQUAL_UINT8_MESSAGE(0, day.led.r + day.led.g + day.led.b, "без огонька, тише вопроса");
    TEST_ASSERT_FALSE(day.ledBreath);

    Choreographer c;
    HeadPose p{0, 0, 0};
    c.play(day.gesture, day.idle, true, 0);
    int poses = 0;
    for (uint32_t t = 0; t < 10000; t += 10) poses += c.tick(t, p);
    TEST_ASSERT_EQUAL_INT16(260, p.pitch);
    for (uint32_t t = 10000; t < 60000; t += 10) poses += c.tick(t, p);
    TEST_ASSERT_TRUE_MESSAGE(poses > 2, "поглядывает на владельца раз в несколько секунд");
    TEST_ASSERT_EQUAL_INT16_MESSAGE(260, p.pitch, "после взгляда на записку снова смотрит на владельца");

    Look night = lookFor(Pose::Note, Light::Off, kHere);
    TEST_ASSERT_EQUAL_UINT8(0, night.screen);
    TEST_ASSERT_EQUAL(Gesture::None, night.gesture);
    TEST_ASSERT_FALSE(night.idle);
    TEST_ASSERT_FALSE(night.torque);
}

void test_an_unknown_pose_draws_calm_and_still_takes_the_light() {
    TEST_ASSERT_TRUE_MESSAGE(faceChanges(Pose::Talking, Light::Full, Pose::Unknown, Light::Soft), "поза новее прошивки не оставляет прежнюю");
    TEST_ASSERT_TRUE(faceChanges(Pose::Talking, Light::Full, Pose::Unknown, Light::Full));
    TEST_ASSERT_FALSE(faceChanges(Pose::Unknown, Light::Soft, Pose::Unknown, Light::Soft));
    TEST_ASSERT_FALSE(faceChanges(Pose::Note, Light::Soft, Pose::Note, Light::Soft));
    Look l = lookFor(Pose::Unknown, Light::Off, kHere);
    TEST_ASSERT_EQUAL_UINT8_MESSAGE(0, l.screen, "ночь и для незнакомой позы ночь");
    TEST_ASSERT_FALSE(l.torque);
    Look day = lookFor(Pose::Unknown, Light::Soft, kHere);
    TEST_ASSERT_EQUAL(Face::Hunger1, day.face);
    TEST_ASSERT_EQUAL(Gesture::Home, day.gesture);
    TEST_ASSERT_EQUAL_UINT8(lookFor(Pose::Bored, Light::Soft, kHere).screen, day.screen);
    TEST_ASSERT_EQUAL_UINT8(0, day.led.r + day.led.g + day.led.b);
}

void test_offline_the_head_rests_like_in_sleep() {
    for (bool resting : {false, true}) {
        Look l = lookFor(Pose::Working, Light::Full, {Presence::Here, false, resting});
        TEST_ASSERT_EQUAL(Face::Sleep, l.face);
        TEST_ASSERT_EQUAL(Gesture::Rest, l.gesture);
        TEST_ASSERT_FALSE(l.torque);
        TEST_ASSERT_FALSE(l.idle);
        TEST_ASSERT_FALSE(l.animate);
        TEST_ASSERT_EQUAL_UINT8(0, l.led.r + l.led.g + l.led.b);
    }
}

void test_face_blinks_and_glances_only_when_lively() {
    Mien mien;
    mien.settle(Face::Hunger1, true, 0);
    int blinks = 0, glances = 0;
    bool was = false;
    for (uint32_t t = 0; t < 60000; t += 10) {
        Frame f = mien.at(t);
        if (f.blink && !was) ++blinks;
        was = f.blink;
        glances += f.front;
        TEST_ASSERT_FALSE(f.mouth);
    }
    TEST_ASSERT_TRUE(blinks >= 9 && blinks <= 24);
    TEST_ASSERT_TRUE(glances > 0);

    mien.settle(Face::Sleep, false, 60000);
    for (uint32_t t = 60000; t < 90000; t += 10) {
        Frame f = mien.at(t);
        TEST_ASSERT_FALSE(f.blink || f.front || f.mouth);
        TEST_ASSERT_EQUAL(Face::Sleep, f.face);
    }
}

void test_reactions_show_over_the_pose_and_end() {
    Mien mien;
    mien.settle(Face::Think, true, 0);
    mien.react(Face::Listen, 2500, 1000);
    TEST_ASSERT_EQUAL(Face::Listen, mien.at(1000).face);
    TEST_ASSERT_FALSE(mien.at(1500).front);
    TEST_ASSERT_FALSE(mien.reactionOver(3000));
    TEST_ASSERT_EQUAL(Face::Think, mien.at(3600).face);
    TEST_ASSERT_TRUE(mien.reactionOver(3600));
    TEST_ASSERT_FALSE(mien.reactionOver(3700));

    mien.settle(Face::Sleep, false, 4000);
    mien.react(Face::Listen, 2500, 4000);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(4100).face);
    mien.react(Face::Poke, 1500, 4200);
    TEST_ASSERT_EQUAL(Face::Poke, mien.at(4300).face);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(6000).face);
    mien.react(Face::Huff, 1800, 7000);
    TEST_ASSERT_EQUAL(Face::Huff, mien.at(8700).face);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(8900).face);
    TEST_ASSERT_FALSE(mien.reacting(8900));

    mien.react(Face::Hunger1, 2500, 10000, true);
    TEST_ASSERT_TRUE(mien.reacting(10000));
    TEST_ASSERT_EQUAL(Face::Hunger1, mien.at(10100).face);
    TEST_ASSERT_TRUE(mien.at(10100).front);
    TEST_ASSERT_EQUAL(Face::Sleep, mien.at(12600).face);
    TEST_ASSERT_FALSE(mien.at(12600).front);
    TEST_ASSERT_FALSE(mien.reacting(12600));
}

void test_mouth_moves_for_the_length_of_the_reply() {
    Mien mien;
    mien.settle(Face::Hunger1, true, 0);
    mien.settle(Face::Talk, true, 100);
    int open = 0;
    for (uint32_t t = 100; t < 1600; t += 10) open += mien.at(t).mouth;
    TEST_ASSERT_TRUE(open > 50 && open < 100);
    TEST_ASSERT_FALSE(mien.at(1700).mouth);

    mien.talk(100, 2000);
    bool shut = false, opened = false;
    for (uint32_t t = 2000; t < 8900; t += 10) {
        bool m = mien.at(t).mouth;
        opened |= m;
        shut |= !m;
        TEST_ASSERT_FALSE(mien.at(t).front);
    }
    TEST_ASSERT_TRUE(opened && shut);
    TEST_ASSERT_FALSE(mien.at(9100).mouth);

    mien.talk(100, 10000);
    mien.settle(Face::Think, true, 10500);
    for (uint32_t t = 10500; t < 11000; t += 10) TEST_ASSERT_FALSE(mien.at(t).mouth);
    mien.settle(Face::Talk, true, 11000);
    TEST_ASSERT_TRUE(mien.at(11000).mouth);
}

static int efont16(const std::string& s) {
    int n = 0;
    for (unsigned char c : s) n += (c & 0xC0) != 0x80;
    return n * 8;
}

void test_captions_fit_the_bubble() {
    const int width = 288;
    const Link links[] = {Link::NoWifi, Link::Connecting, Link::Online, Link::Rejected, Link::WrongServer};
    for (Link l : links) {
        TEST_ASSERT_TRUE(wrap(linkLine(l), width, efont16).size() <= 2);
    }
    TEST_ASSERT_EQUAL_STRING("На связи", linkLine(Link::Online).c_str());
    TEST_ASSERT_EQUAL_STRING("Нет связи", linkLine(Link::Connecting).c_str());
    TEST_ASSERT_EQUAL_STRING("Ищу Wi-Fi", linkLine(Link::NoWifi).c_str());
    TEST_ASSERT_TRUE(linkBroken(Link::Rejected));
    TEST_ASSERT_FALSE(linkBroken(Link::Connecting));
}

void test_key_errors_fit_the_setup_screen() {
    const std::string keys[] = {
        "wss://pi:7878/ws",
        keyFor("{\"url\":\"wss://pi:7878/ws\",\"token\":\"t\",\"role\":\"body\"}"),
        keyFor(std::string("{\"url\":\"ws://pi/ws\",\"fingerprint\":\"") + kPrint + "\",\"token\":\"t\",\"role\":\"body\"}"),
        keyFor(std::string("{\"url\":\"wss://pi:7878/ws\",\"fingerprint\":\"") + kPrint + "\",\"token\":\"t\"}"),
    };
    for (const auto& key : keys) {
        Pairing p;
        std::string error;
        TEST_ASSERT_FALSE(parsePairing(key, p, error));
        TEST_ASSERT_TRUE(wrap(error, 320 - 16, efont16).size() <= 3);
    }
}

void test_wrap_breaks_words_and_long_runs() {
    auto lines = wrap("Ключ не подошёл. Держи палец", 10 * 8, efont16);
    TEST_ASSERT_EQUAL(4, lines.size());
    TEST_ASSERT_EQUAL_STRING("Ключ не", lines[0].c_str());
    TEST_ASSERT_EQUAL_STRING("подошёл.", lines[1].c_str());
    TEST_ASSERT_EQUAL_STRING("палец", lines[3].c_str());
    lines = wrap("абвгдежзик", 4 * 8, efont16);
    TEST_ASSERT_EQUAL(3, lines.size());
    TEST_ASSERT_EQUAL_STRING("абвг", lines[0].c_str());
    TEST_ASSERT_EQUAL_STRING("ик", lines[2].c_str());
    lines = wrap("один\nдва", 100, efont16);
    TEST_ASSERT_EQUAL(2, lines.size());
    TEST_ASSERT_EQUAL(0, wrap("", 100, efont16).size());
}

void test_choreographer_plays_once_and_releases() {
    Choreographer c;
    HeadPose p;
    c.play(Gesture::Nod, false, true, 0);
    int poses = 0;
    for (uint32_t t = 0; t < 5000; t += 10) poses += c.tick(t, p);
    TEST_ASSERT_EQUAL(4, poses);
    TEST_ASSERT_FALSE(c.releaseDue(5000));

    c.play(Gesture::Rest, false, false, 0);
    TEST_ASSERT_TRUE(c.tick(0, p));
    TEST_ASSERT_EQUAL_INT16(30, p.pitch);
    TEST_ASSERT_FALSE(c.releaseDue(1000));
    TEST_ASSERT_TRUE(c.releaseDue(2500));
    TEST_ASSERT_FALSE(c.releaseDue(3000));

    c.play(Gesture::None, false, false, 100);
    TEST_ASSERT_FALSE(c.tick(100, p));
    TEST_ASSERT_TRUE(c.releaseDue(100));
}

void test_reactions_move_the_head_briefly_and_it_comes_back() {
    const Reaction all[] = {Reaction::Startled, Reaction::Pleased, Reaction::Indignant, Reaction::Noticed};
    const Gesture want[] = {Gesture::Recoil, Gesture::Lean, Gesture::Avert, Gesture::Regard};
    for (size_t i = 0; i < 4; ++i) {
        Reacting r;
        TEST_ASSERT_TRUE(reactionFor(all[i], r));
        TEST_ASSERT_EQUAL(want[i], r.gesture);
        Choreographer c;
        HeadPose p{0, 0, 0};
        c.play(r.gesture, false, true, 0);
        uint32_t t = 0;
        while (c.moving(t)) {
            c.tick(t, p);
            t += 10;
        }
        TEST_ASSERT_TRUE_MESSAGE(t <= r.ms, "жест кончается раньше реакции");
        TEST_ASSERT_TRUE(p.pitch != 200 || p.yaw != 0);
        c.play(Gesture::Home, true, true, r.ms);
        TEST_ASSERT_TRUE(c.tick(r.ms, p));
        TEST_ASSERT_EQUAL_INT16(0, p.yaw);
        TEST_ASSERT_EQUAL_INT16(200, p.pitch);
    }
}

void test_the_head_answers_reactions_only_awake_with_the_motors_on() {
    Surroundings day;
    TEST_ASSERT_TRUE(movesHead(lookFor(Pose::Waiting, Light::Full, day)));
    TEST_ASSERT_TRUE(movesHead(lookFor(Pose::Thinking, Light::Soft, day)));
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Waiting, Light::Dim, day)));
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Urgent, Light::Dim, day)));
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Asleep, Light::Off, day)));
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Asleep, Light::Dim, day)));
    Surroundings away;
    away.presence = Presence::Away;
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Waiting, Light::Full, away)));
    Surroundings offline;
    offline.online = false;
    TEST_ASSERT_FALSE(movesHead(lookFor(Pose::Waiting, Light::Full, offline)));
}

void test_choreographer_repeats_idle_rarely() {
    Choreographer c;
    HeadPose p;
    c.play(Gesture::Home, true, true, 0);
    int poses = 0;
    for (uint32_t t = 0; t < 10000; t += 10) poses += c.tick(t, p);
    TEST_ASSERT_EQUAL(1, poses);
    for (uint32_t t = 10000; t < 60000; t += 10) poses += c.tick(t, p);
    TEST_ASSERT_TRUE(poses >= 4);
}

static ServoSample sampled(int pos, int current, int load) {
    return ServoSample{pos, current, load};
}

/// Серва упирается в нужной точке: замер, потом два замера с нагрузкой. true - защита сработала.
static bool presses(StallGuard& g, int target, int pos, uint32_t t0 = 0, int current = 40, int load = 800) {
    int hold = -1;
    g.aim(target, 0, t0);
    g.feed(sampled(pos, 40, 100), t0 + 200, hold);
    g.feed(sampled(pos, current, load), t0 + 250, hold);
    return g.feed(sampled(pos, current, load), t0 + 300, hold);
}

void test_servo_feedback_is_read_with_signs_dropped() {
    uint8_t mem[kServoFeedbackLen] = {};
    mem[0] = 0x02;
    mem[1] = 0x58;
    mem[4] = 0x04 | 0x01;
    mem[5] = 0x2C;
    mem[13] = 0x80 | 0x01;
    mem[14] = 0x5E;
    ServoSample s;
    TEST_ASSERT_TRUE(decodeServoFeedback(mem, s));
    TEST_ASSERT_EQUAL_INT(600, s.pos);
    TEST_ASSERT_EQUAL_INT(300, s.load);
    TEST_ASSERT_EQUAL_INT(350, s.current);
    mem[0] = 0xFF;
    TEST_ASSERT_FALSE_MESSAGE(decodeServoFeedback(mem, s), "положение вне шкалы - ответ испорчен");
}

void test_a_servo_zero_must_lie_near_the_factory_one() {
    TEST_ASSERT_TRUE(validServoZero(460, 460));
    TEST_ASSERT_TRUE(validServoZero(460 + kZeroWindow, 460));
    TEST_ASSERT_FALSE(validServoZero(460 + kZeroWindow + 1, 460));
    TEST_ASSERT_FALSE(validServoZero(460 - kZeroWindow - 1, 460));
    TEST_ASSERT_FALSE(validServoZero(-1, 0));
    TEST_ASSERT_FALSE(validServoZero(1001, 900));
}

void test_a_servo_pressing_on_a_stop_is_held_where_it_stands() {
    StallGuard g;
    TEST_ASSERT_TRUE(presses(g, 800, 700));
    TEST_ASSERT_FALSE_MESSAGE(g.due(5000), "после упора серву не опрашивают до новой цели");
}

void test_the_hold_position_is_where_the_servo_stands() {
    StallGuard g;
    int hold = -1;
    g.aim(800, 0, 0);
    g.feed(sampled(700, 40, 100), 200, hold);
    g.feed(sampled(701, 40, 260), 250, hold);
    TEST_ASSERT_TRUE(g.feed(sampled(701, 40, 420), 300, hold));
    TEST_ASSERT_EQUAL_INT(701, hold);
}

void test_a_current_that_jumps_while_the_servo_stands_counts_as_a_stall() {
    StallGuard g;
    TEST_ASSERT_TRUE(presses(g, 800, 700, 0, 400, 100));
    StallGuard h;
    TEST_ASSERT_FALSE(presses(h, 800, 700, 0, 100, 100));
}

void test_a_servo_on_its_way_is_not_a_stall_even_under_load() {
    StallGuard g;
    int hold = -1;
    g.aim(900, 0, 0);
    int pos = 500;
    for (uint32_t t = 200; t <= 1000; t += 50) {
        pos += 6;
        TEST_ASSERT_FALSE(g.feed(sampled(pos, 400, 900), t, hold));
    }
}

void test_a_servo_standing_without_a_load_is_not_a_stall() {
    StallGuard g;
    int hold = -1;
    g.aim(900, 0, 0);
    for (uint32_t t = 200; t <= 1500; t += 50) TEST_ASSERT_FALSE(g.feed(sampled(500, 40, 100), t, hold));
}

void test_one_jump_of_load_is_not_enough_and_moving_forgets_it() {
    StallGuard g;
    int hold = -1;
    g.aim(900, 0, 0);
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 100), 200, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 800), 250, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(710, 40, 800), 300, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(710, 40, 800), 350, hold));
}

void test_a_new_target_starts_the_count_again() {
    StallGuard g;
    int hold = -1;
    g.aim(900, 0, 0);
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 100), 200, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 800), 250, hold));
    g.aim(950, 0, 260);
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 800), 450, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 800), 500, hold));
}

void test_a_turn_of_the_direction_starts_the_count_again() {
    StallGuard g;
    int hold = -1;
    g.aim(800, 0, 0);
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 100), 200, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(700, 40, 800), 250, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(900, 40, 800), 300, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(900, 40, 800), 350, hold));
    TEST_ASSERT_TRUE(g.feed(sampled(900, 40, 800), 400, hold));
}

void test_a_slow_gesture_under_load_is_not_a_stall_until_its_time_is_out() {
    StallGuard g;
    int hold = -1;
    g.aim(900, 2000, 0);
    for (uint32_t t = 200; t <= 2100; t += 50) TEST_ASSERT_FALSE(g.feed(sampled(600 + static_cast<int>(t / 50), 40, 700), t, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(640, 40, 700), 2200, hold));
    TEST_ASSERT_FALSE(g.feed(sampled(640, 40, 900), 2250, hold));
    TEST_ASSERT_TRUE(g.feed(sampled(640, 40, 900), 2300, hold));
}

void test_a_servo_that_arrived_is_no_longer_asked() {
    StallGuard g;
    g.aim(800, 0, 0);
    int hold = -1;
    TEST_ASSERT_TRUE(g.due(60));
    TEST_ASSERT_FALSE(g.feed(sampled(795, 40, 100), 60, hold));
    TEST_ASSERT_FALSE(g.due(1000));
}

void test_the_servo_is_asked_every_fifty_milliseconds_and_gives_up_after_misses() {
    StallGuard g;
    g.aim(800, 0, 0);
    int hold = -1;
    TEST_ASSERT_TRUE(g.due(100));
    g.feed(sampled(600, 40, 100), 100, hold);
    TEST_ASSERT_FALSE(g.due(149));
    TEST_ASSERT_TRUE(g.due(150));
    g.miss(150);
    g.miss(200);
    TEST_ASSERT_TRUE(g.due(250));
    g.miss(250);
    TEST_ASSERT_FALSE_MESSAGE(g.due(1000), "серва молчит - опрос выключен до новой цели");
    g.aim(700, 0, 1000);
    TEST_ASSERT_TRUE(g.due(1050));
    g.idle();
    TEST_ASSERT_FALSE(g.due(2000));
}

/// Шаги поиска до опроса: снять питание, через 200 мс подать, после пробуждения опросить.
static uint32_t searchedUntilPing(ServoSearch& s, uint32_t from) {
    TEST_ASSERT_EQUAL(ServoSearch::Step::PowerOff, s.tick(from));
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(from + 199));
    TEST_ASSERT_EQUAL(ServoSearch::Step::PowerOn, s.tick(from + 200));
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(from + 200 + kServoWakeMs - 1));
    TEST_ASSERT_EQUAL(ServoSearch::Step::Ping, s.tick(from + 200 + kServoWakeMs));
    return from + 200 + kServoWakeMs;
}

void test_servos_found_at_start_are_not_searched() {
    ServoSearch s;
    s.start(true, 0);
    TEST_ASSERT_FALSE(s.searching());
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(60000));
}

void test_silent_servos_are_searched_every_five_seconds_until_they_answer() {
    ServoSearch s;
    s.start(false, 1000);
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(5999));
    uint32_t pinged = searchedUntilPing(s, 6000);
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(pinged + 60000));
    s.result(false, pinged + 40);
    TEST_ASSERT_EQUAL(1u, s.attempts());
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(pinged + 40 + 4999));
    pinged = searchedUntilPing(s, pinged + 40 + 5000);
    s.result(true, pinged);
    TEST_ASSERT_FALSE(s.searching());
    TEST_ASSERT_EQUAL(2u, s.attempts());
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(pinged + 60000));
}

void test_the_servo_search_survives_the_millis_wrap() {
    ServoSearch s;
    s.start(false, 0xFFFFF000u);
    TEST_ASSERT_EQUAL(ServoSearch::Step::Wait, s.tick(0xFFFFFF00u));
    searchedUntilPing(s, 0xFFFFF000u + 5000);
}

void test_a_result_without_a_ping_changes_nothing() {
    ServoSearch s;
    s.start(false, 0);
    s.result(true, 100);
    TEST_ASSERT_TRUE(s.searching());
    TEST_ASSERT_EQUAL(0u, s.attempts());
}

void test_a_stop_limits_the_target_only_after_the_second_press_in_the_same_place() {
    StallGuard g;
    TEST_ASSERT_TRUE(presses(g, 900, 700, 0));
    TEST_ASSERT_EQUAL_INT_MESSAGE(900, g.clamp(900, 1000), "одно нажатие может быть рукой");
    TEST_ASSERT_TRUE(presses(g, 900, 500, 2000));
    TEST_ASSERT_EQUAL_INT_MESSAGE(900, g.clamp(900, 3000), "другое место - снова первое нажатие");
    TEST_ASSERT_TRUE(presses(g, 900, 505, 4000));
    TEST_ASSERT_EQUAL_INT(505, g.clamp(900, 5000));
    TEST_ASSERT_EQUAL_INT(400, g.clamp(400, 5000));
}

void test_the_first_press_is_forgotten_after_a_while() {
    StallGuard g;
    TEST_ASSERT_TRUE(presses(g, 900, 700, 0));
    TEST_ASSERT_TRUE(presses(g, 900, 700, 31000));
    TEST_ASSERT_EQUAL_INT(900, g.clamp(900, 32000));
}

void test_a_limit_gets_tighter_expires_and_is_reset() {
    StallGuard g;
    presses(g, 900, 700, 0);
    presses(g, 900, 705, 1000);
    TEST_ASSERT_EQUAL_INT(705, g.clamp(900, 2000));
    presses(g, 900, 698, 3000);
    presses(g, 900, 699, 4000);
    TEST_ASSERT_EQUAL_INT_MESSAGE(699, g.clamp(900, 5000), "более низкая граница заменяет прежнюю");
    presses(g, 900, 703, 6000);
    presses(g, 900, 704, 7000);
    TEST_ASSERT_EQUAL_INT_MESSAGE(699, g.clamp(900, 8000), "более высокая прежнюю не ослабляет");
    TEST_ASSERT_EQUAL_INT_MESSAGE(900, g.clamp(900, 7000 + 61000), "рука ушла - граница забыта");
    g.reset();
    TEST_ASSERT_EQUAL_INT(900, g.clamp(900, 8000));
    StallGuard low;
    presses(low, 100, 300, 0);
    presses(low, 100, 302, 1000);
    TEST_ASSERT_EQUAL_INT(302, low.clamp(100, 2000));
    TEST_ASSERT_EQUAL_INT(500, low.clamp(500, 2000));
    low.reset();
    TEST_ASSERT_EQUAL_INT(100, low.clamp(100, 2000));
}

void test_the_battery_clock_counts_only_without_usb_and_reports_a_finished_run() {
    BatteryClock c{BatteryRun()};
    TEST_ASSERT_TRUE(c.feed(0, 0, 100, 4150));
    TEST_ASSERT_EQUAL_INT(100, c.run().from);
    uint32_t saves = 0;
    for (int m = 1; m <= 12; ++m) {
        if (c.feed(m * 60000u, 0, 100 - m, 4100 - m)) ++saves;
    }
    TEST_ASSERT_EQUAL_UINT32(12, c.run().minutes);
    TEST_ASSERT_EQUAL_INT(88, c.run().level);
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(2, saves, "сохранять раз в пять минут, а не каждую");
    TEST_ASSERT_FALSE(c.finished().started());
    TEST_ASSERT_FALSE(c.feed(13 * 60000u, 5050, 88, 4000));
    TEST_ASSERT_TRUE(c.feed(14 * 60000u, 5050, 88, 4000));
    TEST_ASSERT_EQUAL_UINT32(12, c.finished().minutes);
    TEST_ASSERT_EQUAL_INT(100, c.finished().from);
    TEST_ASSERT_EQUAL_INT(88, c.finished().level);
    TEST_ASSERT_FALSE(c.run().started());
    TEST_ASSERT_FALSE_MESSAGE(c.feed(15 * 60000u, 5050, 90, 4050), "под зарядкой сохранять нечего");
}

void test_a_cable_that_bounces_does_not_end_a_run() {
    BatteryClock c{BatteryRun()};
    c.feed(0, 0, 90, 4000);
    c.feed(60000, 0, 89, 3990);
    TEST_ASSERT_FALSE(c.feed(120000, 5000, 89, 4000));
    c.feed(180000, 0, 88, 3980);
    TEST_ASSERT_FALSE(c.feed(240000, 5000, 88, 3990));
    c.feed(300000, 0, 87, 3970);
    TEST_ASSERT_FALSE(c.finished().started());
    TEST_ASSERT_TRUE(c.run().started());
    TEST_ASSERT_EQUAL_INT(90, c.run().from);
}

void test_minutes_left_over_from_one_run_do_not_leak_into_the_next() {
    BatteryClock c{BatteryRun()};
    c.feed(0, 0, 100, 4150);
    c.feed(30000, 0, 100, 4150);
    c.feed(40000, 5000, 100, 4150);
    TEST_ASSERT_TRUE(c.feed(80000, 5000, 100, 4150));
    c.feed(85000, 0, 100, 4150);
    c.feed(115000, 0, 99, 4140);
    TEST_ASSERT_EQUAL_UINT32(0, c.run().minutes);
}

void test_the_battery_clock_goes_on_after_a_reboot_and_skips_gaps() {
    BatteryRun saved;
    saved.minutes = 40;
    saved.from = 100;
    saved.level = 30;
    BatteryClock c{saved};
    c.feed(1000, 0, 29, 3700);
    c.feed(1000 + 60000, 0, 28, 3690);
    TEST_ASSERT_EQUAL_UINT32(41, c.run().minutes);
    TEST_ASSERT_EQUAL_INT_MESSAGE(100, c.run().from, "перезагрузка на батарее счёт не обнуляет");
    c.feed(1000 + 60000 + 20 * 60000, 0, 20, 3600);
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(41, c.run().minutes, "долгая пауза между замерами - тело не работало");
}

void test_a_run_that_ended_before_a_boot_on_usb_is_reported() {
    BatteryRun saved;
    saved.minutes = 95;
    saved.from = 100;
    saved.level = 3;
    saved.millivolts = 3350;
    BatteryClock c{saved};
    TEST_ASSERT_FALSE(c.feed(0, 5000, 3, 3500));
    TEST_ASSERT_TRUE(c.feed(60000, 5000, 4, 3520));
    TEST_ASSERT_EQUAL_UINT32(95, c.finished().minutes);
    TEST_ASSERT_EQUAL_INT(3, c.finished().level);
}


static SleepPlan planOf(std::initializer_list<Window> windows, uint32_t now = 0) {
    SleepPlan p;
    p.now = now;
    for (const Window& w : windows) p.windows[p.count++] = w;
    return p;
}

void test_the_sleep_event_brings_ready_windows_and_the_server_clock() {
    Event ev;
    const char text[] = R"({"type":"sleep","at":1792711815,"windows":[[1792710000,1792740000],[1792796400,1792826400]]})";
    TEST_ASSERT_TRUE(parseEvent(text, strlen(text), strlen(text), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Sleep, ev.kind);
    TEST_ASSERT_EQUAL_UINT32(1792711815, ev.sleep.now);
    TEST_ASSERT_EQUAL_UINT8(2, ev.sleep.count);
    TEST_ASSERT_EQUAL_UINT32(1792710000, ev.sleep.windows[0].from);
    TEST_ASSERT_EQUAL_UINT32(1792826400, ev.sleep.windows[1].to);

    const char none[] = R"({"type":"sleep","at":1792711815,"windows":[]})";
    TEST_ASSERT_TRUE(parseEvent(none, strlen(none), strlen(none), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Sleep, ev.kind);
    TEST_ASSERT_EQUAL_UINT8(0, ev.sleep.count);

    const char bad[] = R"({"type":"sleep","windows":[[5,5],[9,3],[1792710000,1792740000],"x",[7]]})";
    TEST_ASSERT_TRUE(parseEvent(bad, strlen(bad), strlen(bad), ev));
    TEST_ASSERT_EQUAL_UINT8_MESSAGE(1, ev.sleep.count, "пустое, обратное и неполное окно пропущены");
    TEST_ASSERT_EQUAL_UINT32(0, ev.sleep.now);
}

void test_more_windows_than_the_body_holds_keep_the_nearest() {
    std::string text = R"({"type":"sleep","at":1792711815,"windows":[)";
    for (int i = 0; i < 14; ++i) {
        if (i) text += ",";
        text += "[" + std::to_string(1792700000 + i * 100) + "," + std::to_string(1792700050 + i * 100) + "]";
    }
    text += "]}";
    Event ev;
    TEST_ASSERT_TRUE(parseEvent(text.c_str(), text.size(), text.size(), ev));
    TEST_ASSERT_EQUAL_UINT8(kSleepWindows, ev.sleep.count);
    TEST_ASSERT_EQUAL_UINT32(1792700000, ev.sleep.windows[0].from);
}

void test_the_body_sleeps_only_inside_a_window_and_only_without_the_server() {
    BedTime bed;
    TEST_ASSERT_FALSE_MESSAGE(bed.asleepAt(1792720000), "без окон - как без расписания");
    TEST_ASSERT_TRUE(bed.set(planOf({{1792710000, 1792740000}, {1792796400, 1792826400}})));
    TEST_ASSERT_FALSE(bed.asleepAt(1792709999));
    TEST_ASSERT_TRUE(bed.asleepAt(1792710000));
    TEST_ASSERT_TRUE(bed.asleepAt(1792739999));
    TEST_ASSERT_FALSE_MESSAGE(bed.asleepAt(1792740000), "окно кончилось в to");
    TEST_ASSERT_TRUE(bed.asleepAt(1792800000));
    TEST_ASSERT_FALSE_MESSAGE(bed.asleepAt(1792826400 + 5), "окна кончились - как без расписания");
    TEST_ASSERT_FALSE_MESSAGE(bed.asleepAt(0), "часы не знают времени - не спит");

    TEST_ASSERT_TRUE(bed.inBed(false, 1792720000));
    TEST_ASSERT_FALSE_MESSAGE(bed.inBed(true, 1792720000), "со связью ночь ведёт сервер");
}

void test_the_same_windows_are_not_saved_again_and_new_ones_replace_the_old() {
    BedTime bed;
    TEST_ASSERT_TRUE(bed.set(planOf({{10, 20}}, 1792711815)));
    TEST_ASSERT_FALSE_MESSAGE(bed.set(planOf({{10, 20}}, 1792799999)), "время сервера другое, окна те же");
    TEST_ASSERT_TRUE(bed.set(planOf({{10, 20}, {30, 40}})));
    TEST_ASSERT_TRUE(bed.set(planOf({{30, 40}})));
    TEST_ASSERT_FALSE(bed.asleepAt(15));
    TEST_ASSERT_TRUE(bed.asleepAt(35));
    TEST_ASSERT_TRUE_MESSAGE(bed.set(planOf({})), "пустой список снимает расписание");
    TEST_ASSERT_FALSE(bed.asleepAt(35));
}

void test_the_body_clock_converts_between_utc_dates_and_seconds() {
    TEST_ASSERT_EQUAL_UINT32(1792627200, epochOf({2026, 10, 22, 0, 0, 0}));
    TEST_ASSERT_EQUAL_UINT32(1792711815, epochOf({2026, 10, 22, 23, 30, 15}));
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(1709208000, epochOf({2024, 2, 29, 12, 0, 0}), "високосный день");
    TEST_ASSERT_EQUAL_UINT32(4133980799u, epochOf({2100, 12, 31, 23, 59, 59}));
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, epochOf({2000, 1, 1, 0, 0, 0}), "часы без питания стоят на 2000-м");
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 13, 1, 0, 0, 0}));
    for (uint32_t t : {1709208000u, 1792627200u, 1792711815u, 1830297599u, 4133980799u}) {
        Civil c = civilOf(t);
        TEST_ASSERT_EQUAL_UINT32(t, epochOf(c));
    }
    Civil c = civilOf(1792711815);
    TEST_ASSERT_EQUAL_INT(2026, c.year);
    TEST_ASSERT_EQUAL_INT(10, c.month);
    TEST_ASSERT_EQUAL_INT(22, c.day);
    TEST_ASSERT_EQUAL_INT(23, c.hour);
    TEST_ASSERT_EQUAL_INT(30, c.minute);
    TEST_ASSERT_EQUAL_INT(15, c.second);
}

void test_a_sleeping_body_without_the_server_goes_dark_and_does_not_wake_on_touch() {
    BedTime bed;
    bed.set(planOf({{1792710000, 1792740000}}));
    OfflineRest rest;
    auto around = [&](bool online, uint32_t epoch, uint32_t nowMs) {
        return surroundings(Presence::Here, online, rest.resting(online, nowMs), bed, epoch);
    };
    Surroundings day = around(false, 1792700000, 1000);
    TEST_ASSERT_FALSE_MESSAGE(day.resting, "связь только пропала, окна нет - экран ещё горит");
    Surroundings night = around(false, 1792720000, 1000);
    TEST_ASSERT_TRUE(night.resting);
    Look dark = lookFor(Pose::Waiting, Light::Full, night);
    TEST_ASSERT_EQUAL_UINT8(0, dark.screen);
    TEST_ASSERT_FALSE(dark.animate);
    TEST_ASSERT_FALSE(dark.torque);
    rest.touched(2000);
    TEST_ASSERT_TRUE_MESSAGE(around(false, 1792720001, 2000).resting, "ночью касание экран не будит");
    TEST_ASSERT_FALSE_MESSAGE(around(true, 1792720002, 2500).resting, "со связью ночь ведёт сервер");
    TEST_ASSERT_FALSE_MESSAGE(around(false, 0, 3000).resting, "часам нельзя верить - как без расписания");
    Surroundings morning = around(false, 1792740000, 3000);
    TEST_ASSERT_FALSE_MESSAGE(morning.resting, "окно кончилось - как без расписания, касание недавно разбудило");
    TEST_ASSERT_TRUE(lookFor(Pose::Waiting, Light::Full, morning).screen > 0);
}

void test_a_clock_that_cannot_be_right_is_not_believed() {
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, epochOf({2026, 2, 31, 0, 0, 0}), "31 февраля");
    TEST_ASSERT_EQUAL_UINT32_MESSAGE(0, epochOf({2026, 2, 29, 0, 0, 0}), "2026 не високосный");
    TEST_ASSERT_TRUE(epochOf({2028, 2, 29, 0, 0, 0}) > 0);
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 4, 31, 0, 0, 0}));
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 10, 22, 24, 0, 0}));
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 10, 22, 12, 60, 0}));
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 10, 22, 12, 0, 60}));
    TEST_ASSERT_EQUAL_UINT32(0, epochOf({2026, 10, 22, -1, 0, 0}));
    TEST_ASSERT_TRUE(epochOf({2026, 10, 22, 23, 59, 59}) > 0);
}


void test_text_turns_to_read_straight_by_how_the_body_lies() {
    TEST_ASSERT_EQUAL(TextTurn::None, textTurn(Lie::Upright, true));
    TEST_ASSERT_EQUAL(TextTurn::None, textTurn(Lie::Unknown, true));
    TEST_ASSERT_EQUAL(TextTurn::Half, textTurn(Lie::Upturned, true));
    TEST_ASSERT_EQUAL(TextTurn::Half, textTurn(Lie::Upturned, false));
    TEST_ASSERT_EQUAL(TextTurn::Cw90, textTurn(Lie::Left, true));
    TEST_ASSERT_EQUAL(TextTurn::Ccw90, textTurn(Lie::Right, true));
    TEST_ASSERT_EQUAL_MESSAGE(TextTurn::Ccw90, textTurn(Lie::Left, false), "ось y вниз - стороны меняются");
    TEST_ASSERT_EQUAL(TextTurn::Cw90, textTurn(Lie::Right, false));
    TEST_ASSERT_EQUAL_MESSAGE(TextTurn::None, textTurn(Lie::Forward, true), "лицом в пол текста не видно");
    TEST_ASSERT_EQUAL(TextTurn::None, textTurn(Lie::Back, true));
}

void test_unread_comes_as_a_bare_count_and_an_unknown_event_is_skipped() {
    Event ev;
    const char unread[] = R"({"type":"unread","count":3})";
    TEST_ASSERT_TRUE(parseEvent(unread, strlen(unread), strlen(unread), ev));
    TEST_ASSERT_EQUAL(Event::Kind::Unread, ev.kind);
    TEST_ASSERT_EQUAL_UINT32(3, ev.count);

    const char none[] = R"({"type":"unread","count":0})";
    TEST_ASSERT_TRUE(parseEvent(none, strlen(none), strlen(none), ev));
    TEST_ASSERT_EQUAL_UINT32(0, ev.count);

    const char future[] = R"({"type":"weather","count":3})";
    TEST_ASSERT_TRUE(parseEvent(future, strlen(future), strlen(future), ev));
    TEST_ASSERT_EQUAL_MESSAGE(Event::Kind::Other, ev.kind, "незнакомое событие пропускается, а не ломает связь");
}

void test_the_badge_shows_a_count_up_to_nine_then_nine_plus() {
    TEST_ASSERT_EQUAL_UINT8(0, badgeShown(0, 255));
    TEST_ASSERT_EQUAL_STRING("", badgeLabel(badgeShown(0, 255)).c_str());
    TEST_ASSERT_EQUAL_STRING("1", badgeLabel(badgeShown(1, 255)).c_str());
    TEST_ASSERT_EQUAL_STRING("9", badgeLabel(badgeShown(9, 255)).c_str());
    TEST_ASSERT_EQUAL_STRING("9+", badgeLabel(badgeShown(10, 255)).c_str());
    TEST_ASSERT_EQUAL_STRING("9+", badgeLabel(badgeShown(4000000000u, 255)).c_str());
    TEST_ASSERT_EQUAL_UINT8(badgeShown(10, 255), badgeShown(99, 255));
}

void test_the_badge_is_not_drawn_on_a_dark_screen() {
    TEST_ASSERT_EQUAL_UINT8_MESSAGE(0, badgeShown(5, 0), "ночью экран погашен, и надпись его бейджем не освещает");
    TEST_ASSERT_TRUE(badgeShown(5, 1) > 0);
}

void test_the_badge_sits_at_the_readers_top_right_however_the_body_lies() {
    BadgeSpot s = badgeSpot(TextTurn::None, 320, 240, 14, 6);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 300.0f, s.x);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 20.0f, s.y);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 0.0f, s.angle);

    s = badgeSpot(TextTurn::Half, 320, 240, 14, 6);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 20.0f, s.x);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 220.0f, s.y);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 180.0f, s.angle);

    s = badgeSpot(TextTurn::Cw90, 320, 240, 14, 6);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 300.0f, s.x);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 220.0f, s.y);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 90.0f, s.angle);

    s = badgeSpot(TextTurn::Ccw90, 320, 240, 14, 6);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 20.0f, s.x);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, 20.0f, s.y);
    TEST_ASSERT_FLOAT_WITHIN(0.01f, -90.0f, s.angle);
}

void test_text_turns_only_after_the_position_holds_and_returns_when_stood_up() {
    Motion m;
    Touch out = Touch::Poke;
    uint32_t t = 0;
    for (; t < 2000; t += 50) m.feed(0, 1, 0, t, out);
    TEST_ASSERT_EQUAL(TextTurn::None, m.turn());
    m.feed(0, -1, 0, t, out);
    TEST_ASSERT_EQUAL_MESSAGE(TextTurn::None, m.turn(), "миг вверх ногами - текст не мигает");
    m.feed(0, -1, 0, t + 200, out);
    TEST_ASSERT_EQUAL(TextTurn::None, m.turn());
    m.feed(0, -1, 0, t + 350, out);
    TEST_ASSERT_EQUAL(TextTurn::Half, m.turn());
    t += 3000;
    m.feed(0, 1, 0, t, out);
    m.feed(0, 1, 0, t + 500, out);
    TEST_ASSERT_EQUAL_MESSAGE(TextTurn::Half, m.turn(), "поставили, но стоит ещё не долго");
    m.feed(0, 1, 0, t + 1000, out);
    TEST_ASSERT_EQUAL(TextTurn::None, m.turn());
    t += 1100;
    m.feed(1, 0, 0, t, out);
    m.feed(1, 0, 0, t + 300, out);
    TEST_ASSERT_EQUAL(TextTurn::Cw90, m.turn());
}

void test_the_server_opens_a_voice_window_for_some_seconds() {
    sima::Event ev;
    const char* listen = R"({"type":"listen","seconds":15})";
    TEST_ASSERT_TRUE(sima::parseEvent(listen, strlen(listen), strlen(listen), ev));
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Event::Kind::Listen), static_cast<int>(ev.kind));
    TEST_ASSERT_EQUAL_UINT32(15, ev.seconds);
    const char* long_ = R"({"type":"listen","seconds":600})";
    TEST_ASSERT_TRUE(sima::parseEvent(long_, strlen(long_), strlen(long_), ev));
    TEST_ASSERT_EQUAL_UINT32(sima::kListenMaxSeconds, ev.seconds);
    const char* empty = R"({"type":"listen","seconds":0})";
    TEST_ASSERT_TRUE(sima::parseEvent(empty, strlen(empty), strlen(empty), ev));
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Event::Kind::Other), static_cast<int>(ev.kind));
    TEST_ASSERT_EQUAL_STRING(R"({"type":"speech","bytes":480044})", sima::speechMessage(480044).c_str());
    TEST_ASSERT_EQUAL_STRING(R"({"type":"speech","bytes":0})", sima::speechMessage(0).c_str());
}

void test_a_long_frame_sent_in_pieces_is_the_same_frame() {
    std::vector<uint8_t> payload(70000);
    for (size_t i = 0; i < payload.size(); ++i) payload[i] = static_cast<uint8_t>(i * 7);
    const uint8_t mask[4] = {0x11, 0x22, 0x33, 0x44};
    std::vector<uint8_t> whole(payload.size() + 14);
    size_t n = sima::ws::encodeFrame(sima::ws::Binary, payload.data(), payload.size(), mask, whole.data());
    whole.resize(n);
    uint8_t head[14];
    size_t h = sima::ws::encodeHeader(sima::ws::Binary, payload.size(), mask, head);
    std::vector<uint8_t> pieces(head, head + h);
    for (size_t at = 0; at < payload.size(); at += 509) {
        size_t len = payload.size() - at < 509 ? payload.size() - at : 509;
        uint8_t buf[509];
        memcpy(buf, payload.data() + at, len);
        sima::ws::maskBytes(buf, len, mask, at);
        pieces.insert(pieces.end(), buf, buf + len);
    }
    TEST_ASSERT_EQUAL_size_t(whole.size(), pieces.size());
    TEST_ASSERT_EQUAL_MEMORY(whole.data(), pieces.data(), whole.size());
    sima::ws::Header parsed;
    TEST_ASSERT_EQUAL_size_t(h, sima::ws::parseHeader(head, h, parsed));
    TEST_ASSERT_EQUAL_UINT64(70000, parsed.length);
}

namespace {

sima::Listening::Step feedFor(sima::Listening& l, float level, uint32_t ms, uint32_t& at) {
    sima::Listening::Step step = sima::Listening::Step::More;
    for (uint32_t t = 0; t < ms && step == sima::Listening::Step::More; t += 100) {
        step = l.feed(level, 100);
        at += 100;
    }
    return step;
}

}  // namespace

void test_listening_ends_on_a_pause_after_speech() {
    sima::Listening l;
    l.start(15000);
    uint32_t at = 0;
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::More), static_cast<int>(feedFor(l, 150, 800, at)));
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::More), static_cast<int>(feedFor(l, 3000, 2000, at)));
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::Spoke), static_cast<int>(feedFor(l, 150, 5000, at)));
    TEST_ASSERT_EQUAL_UINT32(3800, at);
}

void test_in_a_noisy_room_listening_still_ends_on_a_pause() {
    sima::Listening l;
    l.start(15000);
    uint32_t at = 0;
    feedFor(l, 1000, 1500, at);
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::More), static_cast<int>(feedFor(l, 5000, 2000, at)));
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::Spoke), static_cast<int>(feedFor(l, 1000, 5000, at)));
    TEST_ASSERT_EQUAL_UINT32(4500, at);
    l.start(15000);
    at = 0;
    TEST_ASSERT_EQUAL_MESSAGE(static_cast<int>(sima::Listening::Step::Silent),
                              static_cast<int>(feedFor(l, 1000, 15000, at)), "фон выше порога без речи - не речь");
}

void test_a_silent_start_and_the_rustle_of_a_pet_do_not_set_the_bar() {
    sima::Listening l;
    l.start(15000);
    for (float level : {150.0f, 4000.0f, 4000.0f, 4000.0f}) l.feed(level, 100);
    uint32_t at = 400;
    TEST_ASSERT_EQUAL_MESSAGE(static_cast<int>(sima::Listening::Step::Silent), static_cast<int>(feedFor(l, 150, 10000, at)),
                              "шорох поглаживания в первые доли секунды - не речь");
    l.start(15000);
    at = 0;
    feedFor(l, 150, 400, at);
    feedFor(l, 0, 200, at);
    feedFor(l, 1000, 2000, at);
    TEST_ASSERT_FALSE_MESSAGE(l.spoke(), "ровный ноль не опускает порог под шум комнаты");
    TEST_ASSERT_EQUAL_FLOAT(1000.0f, l.floor());
}

void test_a_recording_goes_only_to_the_session_that_opened_the_window() {
    TEST_ASSERT_TRUE(sima::sameSession(3, 3));
    TEST_ASSERT_FALSE(sima::sameSession(3, 4));
    TEST_ASSERT_FALSE(sima::sameSession(3, 0));
    TEST_ASSERT_FALSE(sima::sameSession(0, 0));
}

void test_a_hushed_voice_lets_the_face_listen() {
    using sima::Face;
    sima::Mien mien;
    mien.settle(Face::Hunger1, true, 0);
    mien.speak(3000, 100);
    mien.react(Face::Listen, 5000, 200);
    TEST_ASSERT_TRUE(mien.at(300).face != Face::Listen);
    mien.hush();
    mien.react(Face::Listen, 5000, 400);
    TEST_ASSERT_EQUAL(Face::Listen, mien.at(500).face);
}

void test_listening_without_speech_ends_empty_and_a_click_is_not_speech() {
    sima::Listening l;
    l.start(15000);
    uint32_t at = 0;
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::More), static_cast<int>(feedFor(l, 150, 1000, at)));
    l.feed(5000, 100);
    at += 100;
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::Silent), static_cast<int>(feedFor(l, 150, 10000, at)));
    TEST_ASSERT_EQUAL_UINT32(5000, at);
    TEST_ASSERT_FALSE(l.spoke());
}

void test_listening_stops_at_the_window_end_and_a_noisy_room_raises_the_bar() {
    sima::Listening l;
    l.start(15000);
    uint32_t at = 0;
    sima::Listening::Step step = sima::Listening::Step::More;
    for (uint32_t i = 0; step == sima::Listening::Step::More && i < 200; ++i) {
        step = l.feed(i % 4 == 3 ? 300 : 3000, 100);
        at += 100;
    }
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::Spoke), static_cast<int>(step));
    TEST_ASSERT_EQUAL_UINT32(15000, at);
    l.start(15000);
    at = 0;
    feedFor(l, 500, 500, at);
    TEST_ASSERT_EQUAL(static_cast<int>(sima::Listening::Step::Silent), static_cast<int>(feedFor(l, 1200, 10000, at)));
    TEST_ASSERT_FALSE(l.spoke());
}

void test_a_recording_becomes_a_wav_the_server_reads() {
    std::vector<uint8_t> wav(44 + 2 * 1600);
    for (size_t i = 0; i < 1600; ++i) {
        int16_t v = static_cast<int16_t>(i);
        memcpy(wav.data() + 44 + 2 * i, &v, 2);
    }
    sima::wavHeader(wav.data(), 1600, 16000);
    sima::Wav w;
    TEST_ASSERT_TRUE(sima::parseWav(wav.data(), wav.size(), w));
    TEST_ASSERT_EQUAL_UINT32(16000, w.rate);
    TEST_ASSERT_EQUAL_size_t(1600, w.count);
    TEST_ASSERT_EQUAL_UINT32(100, w.ms);
    int16_t tone[4] = {1000, -1000, 1000, -1000};
    TEST_ASSERT_EQUAL_FLOAT(1000.0f, sima::rms(tone, 4));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_pairing_key_from_server_parses);
    RUN_TEST(test_pairing_refuses_garbage_and_missing_pin);
    RUN_TEST(test_pairing_refuses_the_app_key);
    RUN_TEST(test_fingerprint_ignores_format);
    RUN_TEST(test_endpoint_defaults_and_errors);
    RUN_TEST(test_events_from_protocol);
    RUN_TEST(test_reactions_come_with_a_phrase_or_without);
    RUN_TEST(test_body_events_carry_no_text);
    RUN_TEST(test_full_client_events_mean_nothing_to_the_body);
    RUN_TEST(test_the_body_tells_the_server_only_which_touch);
    RUN_TEST(test_lux_from_both_channels);
    RUN_TEST(test_own_screen_light_is_measured_per_step_and_taken_out_of_the_room);
    RUN_TEST(test_room_light_changes_only_when_it_holds);
    RUN_TEST(test_a_hand_near_the_face_is_one_near);
    RUN_TEST(test_sun_and_a_thing_left_in_front_do_not_count_as_a_hand);
    RUN_TEST(test_three_jolts_in_a_second_are_a_shake);
    RUN_TEST(test_turned_over_and_fallen_are_told_once_and_standing_again_settles);
    RUN_TEST(test_up_is_learned_from_how_the_body_stands);
    RUN_TEST(test_up_is_not_learned_lying_down);
    RUN_TEST(test_reactions_light_the_screen_only_for_own_touch_and_not_above_night);
    RUN_TEST(test_screen_touches_find_the_braid);
    RUN_TEST(test_a_stroke_over_the_head_is_one_pet);
    RUN_TEST(test_text_is_cut_on_a_letter);
    RUN_TEST(test_voice_event_brings_caption_and_sound_size);
    RUN_TEST(test_sound_is_the_next_binary_frame_of_the_promised_size);
    RUN_TEST(test_wav_from_the_voice_service_plays);
    RUN_TEST(test_wav_that_the_speaker_cannot_play_is_refused);
    RUN_TEST(test_mouth_moves_while_the_voice_sounds_over_any_face);
    RUN_TEST(test_a_touch_does_not_cut_into_a_sounding_line);
    RUN_TEST(test_a_voice_waits_for_its_sound_and_goes_alone_without_it);
    RUN_TEST(test_ws_upgrade_and_frames);
    RUN_TEST(test_ld2410_report_frame);
    RUN_TEST(test_mr24_presence_frame);
    RUN_TEST(test_presence_needs_long_silence_to_leave);
    RUN_TEST(test_without_radar_the_owner_counts_as_here);
    RUN_TEST(test_dark_screen_and_absence_keep_the_body_still);
    RUN_TEST(test_light_from_the_server_sets_the_screen);
    RUN_TEST(test_day_looks_are_soft);
    RUN_TEST(test_a_long_time_offline_the_screen_rests_and_a_touch_wakes_it);
    RUN_TEST(test_poses_draw_like_the_mac_client);
    RUN_TEST(test_a_note_glances_at_the_owner_quietly_and_not_at_night);
    RUN_TEST(test_an_unknown_pose_draws_calm_and_still_takes_the_light);
    RUN_TEST(test_dreams_are_sleep_with_a_cloud);
    RUN_TEST(test_what_waits_for_the_owner_moves_the_head);
    RUN_TEST(test_offline_the_head_rests_like_in_sleep);
    RUN_TEST(test_face_blinks_and_glances_only_when_lively);
    RUN_TEST(test_reactions_show_over_the_pose_and_end);
    RUN_TEST(test_mouth_moves_for_the_length_of_the_reply);
    RUN_TEST(test_captions_fit_the_bubble);
    RUN_TEST(test_key_errors_fit_the_setup_screen);
    RUN_TEST(test_wrap_breaks_words_and_long_runs);
    RUN_TEST(test_choreographer_plays_once_and_releases);
    RUN_TEST(test_choreographer_repeats_idle_rarely);
    RUN_TEST(test_reactions_move_the_head_briefly_and_it_comes_back);
    RUN_TEST(test_the_head_answers_reactions_only_awake_with_the_motors_on);
    RUN_TEST(test_servo_feedback_is_read_with_signs_dropped);
    RUN_TEST(test_a_servo_zero_must_lie_near_the_factory_one);
    RUN_TEST(test_a_servo_pressing_on_a_stop_is_held_where_it_stands);
    RUN_TEST(test_the_hold_position_is_where_the_servo_stands);
    RUN_TEST(test_a_current_that_jumps_while_the_servo_stands_counts_as_a_stall);
    RUN_TEST(test_a_servo_on_its_way_is_not_a_stall_even_under_load);
    RUN_TEST(test_a_servo_standing_without_a_load_is_not_a_stall);
    RUN_TEST(test_one_jump_of_load_is_not_enough_and_moving_forgets_it);
    RUN_TEST(test_a_new_target_starts_the_count_again);
    RUN_TEST(test_a_turn_of_the_direction_starts_the_count_again);
    RUN_TEST(test_a_slow_gesture_under_load_is_not_a_stall_until_its_time_is_out);
    RUN_TEST(test_a_servo_that_arrived_is_no_longer_asked);
    RUN_TEST(test_the_servo_is_asked_every_fifty_milliseconds_and_gives_up_after_misses);
    RUN_TEST(test_servos_found_at_start_are_not_searched);
    RUN_TEST(test_silent_servos_are_searched_every_five_seconds_until_they_answer);
    RUN_TEST(test_the_servo_search_survives_the_millis_wrap);
    RUN_TEST(test_a_result_without_a_ping_changes_nothing);
    RUN_TEST(test_a_stop_limits_the_target_only_after_the_second_press_in_the_same_place);
    RUN_TEST(test_the_first_press_is_forgotten_after_a_while);
    RUN_TEST(test_a_limit_gets_tighter_expires_and_is_reset);
    RUN_TEST(test_the_battery_clock_counts_only_without_usb_and_reports_a_finished_run);
    RUN_TEST(test_a_cable_that_bounces_does_not_end_a_run);
    RUN_TEST(test_minutes_left_over_from_one_run_do_not_leak_into_the_next);
    RUN_TEST(test_the_battery_clock_goes_on_after_a_reboot_and_skips_gaps);
    RUN_TEST(test_a_run_that_ended_before_a_boot_on_usb_is_reported);
    RUN_TEST(test_the_sleep_event_brings_ready_windows_and_the_server_clock);
    RUN_TEST(test_more_windows_than_the_body_holds_keep_the_nearest);
    RUN_TEST(test_the_body_sleeps_only_inside_a_window_and_only_without_the_server);
    RUN_TEST(test_the_same_windows_are_not_saved_again_and_new_ones_replace_the_old);
    RUN_TEST(test_the_body_clock_converts_between_utc_dates_and_seconds);
    RUN_TEST(test_a_sleeping_body_without_the_server_goes_dark_and_does_not_wake_on_touch);
    RUN_TEST(test_a_clock_that_cannot_be_right_is_not_believed);
    RUN_TEST(test_text_turns_to_read_straight_by_how_the_body_lies);
    RUN_TEST(test_unread_comes_as_a_bare_count_and_an_unknown_event_is_skipped);
    RUN_TEST(test_the_badge_shows_a_count_up_to_nine_then_nine_plus);
    RUN_TEST(test_the_badge_is_not_drawn_on_a_dark_screen);
    RUN_TEST(test_the_badge_sits_at_the_readers_top_right_however_the_body_lies);
    RUN_TEST(test_text_turns_only_after_the_position_holds_and_returns_when_stood_up);
    RUN_TEST(test_the_server_opens_a_voice_window_for_some_seconds);
    RUN_TEST(test_a_long_frame_sent_in_pieces_is_the_same_frame);
    RUN_TEST(test_listening_ends_on_a_pause_after_speech);
    RUN_TEST(test_in_a_noisy_room_listening_still_ends_on_a_pause);
    RUN_TEST(test_a_silent_start_and_the_rustle_of_a_pet_do_not_set_the_bar);
    RUN_TEST(test_a_recording_goes_only_to_the_session_that_opened_the_window);
    RUN_TEST(test_a_hushed_voice_lets_the_face_listen);
    RUN_TEST(test_listening_without_speech_ends_empty_and_a_click_is_not_speech);
    RUN_TEST(test_listening_stops_at_the_window_end_and_a_noisy_room_raises_the_bar);
    RUN_TEST(test_a_recording_becomes_a_wav_the_server_reads);
    return UNITY_END();
}
