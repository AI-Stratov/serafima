// Разбор JSON-событий сервера.
#include "events.h"

#include <ArduinoJson.h>

#include <cstring>

namespace sima {

namespace {

template <typename T, size_t N>
T named(const char* name, const char* const (&names)[N], T unknown) {
    if (!name) return unknown;
    for (size_t i = 0; i < N; ++i) {
        if (std::strcmp(names[i], name) == 0) return static_cast<T>(i);
    }
    return unknown;
}

/// Имена в порядке зеркальных перечислений: индекс и есть значение.
const char* const kPoses[] = {"waiting", "bored",   "impatient", "thinking", "working", "talking",
                              "done",    "trouble", "tired",     "asleep",   "dreaming", "urgent",  "asking", "note"};
const char* const kLights[] = {"full", "soft", "low", "dim", "off"};
const char* const kReactions[] = {"listening",    "startled",  "pleased",   "indignant",  "noticed", "dizzy",
                                  "upturned",     "fell_forward", "fell_back", "fell_left", "fell_right", "calmed"};
const char* const kTouches[] = {"poke",      "pet",       "braid",     "near",       "shake",
                                "upturn",    "fall_forward", "fall_back", "fall_left", "fall_right", "settle"};
const char* const kRooms[] = {"dark", "dusk", "bright"};

}  // namespace

bool parseEvent(const char* data, size_t len, size_t total, Event& out) {
    out = Event{};
    if (len < total) return true;
    JsonDocument doc;
    if (deserializeJson(doc, data, len) != DeserializationError::Ok) return false;
    const char* type = doc["type"];
    if (!type) return false;
    if (std::strcmp(type, "face") == 0) {
        out.kind = Event::Kind::Face;
        out.pose = named(doc["pose"], kPoses, Pose::Unknown);
        out.light = named(doc["light"], kLights, Light::Unknown);
    } else if (std::strcmp(type, "react") == 0) {
        out.kind = Event::Kind::React;
        out.reaction = named(doc["reaction"], kReactions, Reaction::Unknown);
        const char* text = doc["text"];
        if (text) out.text = text;
    } else if (std::strcmp(type, "spoke") == 0) {
        out.kind = Event::Kind::Spoke;
        out.chars = doc["chars"] | static_cast<uint32_t>(0);
    } else if (std::strcmp(type, "voice") == 0) {
        out.kind = Event::Kind::Voice;
        const char* text = doc["text"];
        if (text) out.text = text;
        out.audio = doc["audio"] | static_cast<uint32_t>(0);
        out.yields = doc["reaction"] | false;
    } else if (std::strcmp(type, "sleep") == 0) {
        out.kind = Event::Kind::Sleep;
        out.sleep.now = doc["at"] | static_cast<uint32_t>(0);
        for (JsonVariantConst pair : doc["windows"].as<JsonArrayConst>()) {
            if (out.sleep.count >= kSleepWindows) break;
            Window w{pair[0] | static_cast<uint32_t>(0), pair[1] | static_cast<uint32_t>(0)};
            if (w.from > 0 && w.to > w.from) out.sleep.windows[out.sleep.count++] = w;
        }
    } else if (std::strcmp(type, "listen") == 0) {
        out.kind = Event::Kind::Listen;
        out.seconds = doc["seconds"] | static_cast<uint32_t>(0);
        if (out.seconds > kListenMaxSeconds) out.seconds = kListenMaxSeconds;
        if (out.seconds == 0) out.kind = Event::Kind::Other;
    } else if (std::strcmp(type, "unread") == 0) {
        out.kind = Event::Kind::Unread;
        out.count = doc["count"] | static_cast<uint32_t>(0);
    } else if (std::strcmp(type, "hello") == 0) {
        out.kind = Event::Kind::Hello;
        const char* name = doc["persona"]["name"];
        if (name) out.persona = name;
    }
    return true;
}

std::string touchMessage(Touch touch) {
    return std::string(R"({"type":"touch","touch":")") + kTouches[static_cast<size_t>(touch)] + "\"}";
}

std::string roomMessage(Room room) {
    return std::string(R"({"type":"room","light":")") + kRooms[static_cast<size_t>(room)] + "\"}";
}

std::string speechMessage(uint32_t bytes) {
    return std::string(R"({"type":"speech","bytes":)") + std::to_string(bytes) + "}";
}

size_t fitUtf8(const std::string& text, size_t max) {
    if (text.size() <= max) return text.size();
    size_t n = max;
    while (n > 0 && (static_cast<uint8_t>(text[n]) & 0xC0) == 0x80) --n;
    return n;
}

}  // namespace sima
