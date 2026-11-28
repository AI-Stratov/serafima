// Кадры WebSocket для клиента.
#include "ws.h"

#include "pairing.h"

namespace sima::ws {

std::string upgradeRequest(const std::string& host, uint16_t port, const std::string& path, const std::string& token,
                           const std::string& key) {
    std::string target = path + (path.find('?') == std::string::npos ? "?" : "&") + "token=" + percentEncode(token);
    std::string req;
    req += "GET " + target + " HTTP/1.1\r\n";
    req += "Host: " + host + ":" + std::to_string(port) + "\r\n";
    req += "Upgrade: websocket\r\n";
    req += "Connection: Upgrade\r\n";
    req += "Sec-WebSocket-Key: " + key + "\r\n";
    req += "Sec-WebSocket-Version: 13\r\n";
    req += "User-Agent: sima-stackchan\r\n";
    req += "\r\n";
    return req;
}

int statusCode(const std::string& line) {
    if (line.rfind("HTTP/1.", 0) != 0) return 0;
    size_t space = line.find(' ');
    if (space == std::string::npos || line.size() < space + 4) return 0;
    int code = 0;
    for (size_t i = space + 1; i < space + 4; ++i) {
        char c = line[i];
        if (c < '0' || c > '9') return 0;
        code = code * 10 + (c - '0');
    }
    return code;
}

size_t parseHeader(const uint8_t* data, size_t len, Header& out) {
    if (len < 2) return 0;
    out.fin = (data[0] & 0x80) != 0;
    out.opcode = data[0] & 0x0F;
    out.masked = (data[1] & 0x80) != 0;
    uint8_t base = data[1] & 0x7F;
    size_t size = 2;
    if (base == 126) {
        if (len < 4) return 0;
        out.length = (static_cast<uint64_t>(data[2]) << 8) | data[3];
        size = 4;
    } else if (base == 127) {
        if (len < 10) return 0;
        out.length = 0;
        for (int i = 2; i < 10; ++i) out.length = (out.length << 8) | data[i];
        size = 10;
    } else {
        out.length = base;
    }
    if (out.masked) size += 4;
    if (len < size) return 0;
    out.size = size;
    return size;
}

size_t encodeHeader(uint8_t opcode, uint64_t len, const uint8_t mask[4], uint8_t out[14]) {
    size_t n = 0;
    out[n++] = static_cast<uint8_t>(0x80 | (opcode & 0x0F));
    if (len < 126) {
        out[n++] = static_cast<uint8_t>(0x80 | len);
    } else if (len <= 0xFFFF) {
        out[n++] = 0x80 | 126;
        out[n++] = static_cast<uint8_t>(len >> 8);
        out[n++] = static_cast<uint8_t>(len);
    } else {
        out[n++] = 0x80 | 127;
        for (int shift = 56; shift >= 0; shift -= 8) out[n++] = static_cast<uint8_t>(len >> shift);
    }
    for (int i = 0; i < 4; ++i) out[n++] = mask[i];
    return n;
}

void maskBytes(uint8_t* data, size_t len, const uint8_t mask[4], uint64_t offset) {
    for (size_t i = 0; i < len; ++i) data[i] ^= mask[(offset + i) % 4];
}

size_t encodeFrame(uint8_t opcode, const uint8_t* payload, size_t len, const uint8_t mask[4], uint8_t* out) {
    size_t n = encodeHeader(opcode, len, mask, out);
    for (size_t i = 0; i < len; ++i) out[n + i] = payload[i];
    maskBytes(out + n, len, mask, 0);
    return n + len;
}

std::string base64(const uint8_t* data, size_t len) {
    static const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    for (size_t i = 0; i < len; i += 3) {
        uint32_t chunk = static_cast<uint32_t>(data[i]) << 16;
        if (i + 1 < len) chunk |= static_cast<uint32_t>(data[i + 1]) << 8;
        if (i + 2 < len) chunk |= data[i + 2];
        out.push_back(alphabet[(chunk >> 18) & 0x3F]);
        out.push_back(alphabet[(chunk >> 12) & 0x3F]);
        out.push_back(i + 1 < len ? alphabet[(chunk >> 6) & 0x3F] : '=');
        out.push_back(i + 2 < len ? alphabet[chunk & 0x3F] : '=');
    }
    return out;
}

}  // namespace sima::ws
