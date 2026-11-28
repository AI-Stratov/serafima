// Разбор ключа подключения, адреса wss:// и отпечатка сертификата.
#include "pairing.h"

#include <ArduinoJson.h>

#include <cstring>

namespace sima {

namespace {

const char kPrefix[] = "serafima:";
const char kBroken[] = "Ключ подключения повреждён: скопируй его целиком.";

int base64Value(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '-' || c == '+') return 62;
    if (c == '_' || c == '/') return 63;
    return -1;
}

bool decodeBase64Url(const std::string& text, std::string& out) {
    out.clear();
    uint32_t acc = 0;
    int bits = 0;
    for (char c : text) {
        if (c == '=') break;
        int v = base64Value(c);
        if (v < 0) return false;
        acc = (acc << 6) | static_cast<uint32_t>(v);
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            out.push_back(static_cast<char>((acc >> bits) & 0xFF));
        }
    }
    return bits < 6;
}

std::string trim(const std::string& s) {
    const char* space = " \t\r\n";
    size_t start = s.find_first_not_of(space);
    if (start == std::string::npos) return "";
    size_t end = s.find_last_not_of(space);
    return s.substr(start, end - start + 1);
}

int hexValue(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

}  // namespace

bool parsePairing(const std::string& key, Pairing& out, std::string& error) {
    std::string text = trim(key);
    if (text.rfind(kPrefix, 0) != 0) {
        error = "Это не ключ подключения: он начинается с serafima:";
        return false;
    }
    std::string json;
    if (!decodeBase64Url(trim(text.substr(sizeof(kPrefix) - 1)), json)) {
        error = kBroken;
        return false;
    }
    JsonDocument doc;
    if (deserializeJson(doc, json) != DeserializationError::Ok) {
        error = kBroken;
        return false;
    }
    const char* url = doc["url"];
    const char* token = doc["token"];
    const char* fingerprint = doc["fingerprint"];
    if (!url || !token) {
        error = kBroken;
        return false;
    }
    Endpoint endpoint;
    if (!parseEndpoint(url, endpoint)) {
        error = "В ключе адрес не wss:// - сервер принимает клиентов только по TLS.";
        return false;
    }
    uint8_t digest[32];
    if (!fingerprint || !parseFingerprint(fingerprint, digest)) {
        error = "В ключе нет отпечатка сертификата сервера, а без него тело не может проверить сервер.";
        return false;
    }
    const char* role = doc["role"];
    if (!role || std::strcmp(role, "body") != 0) {
        error = "Это ключ приложения, а нужен ключ тела: на сервере sudo serafima pair --body.";
        return false;
    }
    out.url = url;
    out.token = token;
    out.fingerprint = fingerprint;
    return true;
}

bool parseEndpoint(const std::string& url, Endpoint& out) {
    const std::string scheme = "wss://";
    if (url.rfind(scheme, 0) != 0) return false;
    std::string rest = url.substr(scheme.size());
    size_t slash = rest.find('/');
    std::string authority = rest.substr(0, slash);
    out.path = slash == std::string::npos ? "/" : rest.substr(slash);
    out.port = 443;
    size_t colon = authority.rfind(':');
    if (colon != std::string::npos && authority.find(']') == std::string::npos) {
        std::string port = authority.substr(colon + 1);
        if (port.empty() || port.size() > 5) return false;
        uint32_t value = 0;
        for (char c : port) {
            if (c < '0' || c > '9') return false;
            value = value * 10 + static_cast<uint32_t>(c - '0');
        }
        if (value == 0 || value > 65535) return false;
        out.port = static_cast<uint16_t>(value);
        authority = authority.substr(0, colon);
    }
    out.host = authority;
    return !out.host.empty();
}

bool parseFingerprint(const std::string& text, uint8_t out[32]) {
    int count = 0;
    int high = -1;
    for (char c : text) {
        int v = hexValue(c);
        if (v < 0) continue;
        if (count >= 32) return false;
        if (high < 0) {
            high = v;
        } else {
            out[count++] = static_cast<uint8_t>((high << 4) | v);
            high = -1;
        }
    }
    return count == 32 && high < 0;
}

std::string percentEncode(const std::string& text) {
    static const char hex[] = "0123456789ABCDEF";
    std::string out;
    for (unsigned char c : text) {
        bool plain = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' ||
                     c == '_' || c == '.' || c == '~';
        if (plain) {
            out.push_back(static_cast<char>(c));
        } else {
            out.push_back('%');
            out.push_back(hex[c >> 4]);
            out.push_back(hex[c & 0xF]);
        }
    }
    return out;
}

}  // namespace sima
