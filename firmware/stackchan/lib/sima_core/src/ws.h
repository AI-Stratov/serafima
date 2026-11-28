// Кадры WebSocket (RFC 6455) для клиента: запрос на переход и маскированные кадры.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace sima::ws {

enum Opcode : uint8_t { Continuation = 0x0, Text = 0x1, Binary = 0x2, Close = 0x8, Ping = 0x9, Pong = 0xA };

struct Header {
    bool fin = false;
    uint8_t opcode = 0;
    bool masked = false;
    uint64_t length = 0;
    size_t size = 0;
};

std::string upgradeRequest(const std::string& host, uint16_t port, const std::string& path, const std::string& token,
                           const std::string& key);

/// Код ответа из первой строки, 0 - строка не похожа на HTTP.
int statusCode(const std::string& line);

/// 0 - байтов пока не хватает на заголовок.
size_t parseHeader(const uint8_t* data, size_t len, Header& out);

/// Клиент обязан маскировать каждый кадр; `out` должен вмещать `len + 14` байт.
size_t encodeFrame(uint8_t opcode, const uint8_t* payload, size_t len, const uint8_t mask[4], uint8_t* out);

/// Заголовок кадра длиной `len` без самих данных: большой кадр уходит кусками из PSRAM, не собираясь целиком во внутренней памяти.
size_t encodeHeader(uint8_t opcode, uint64_t len, const uint8_t mask[4], uint8_t out[14]);

/// Маска на кусок данных, начинающийся с байта `offset` кадра.
void maskBytes(uint8_t* data, size_t len, const uint8_t mask[4], uint64_t offset);

std::string base64(const uint8_t* data, size_t len);

}  // namespace sima::ws
