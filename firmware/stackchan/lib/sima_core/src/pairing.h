// Ключ подключения к серверу Симы и адрес из него.
#pragma once

#include <cstdint>
#include <string>

namespace sima {

struct Pairing {
    std::string url;
    std::string fingerprint;
    std::string token;
};

struct Endpoint {
    std::string host;
    uint16_t port = 443;
    std::string path;
};

/// Формат ключа задаёт `serafima-stackchan-pair` на сервере: `serafima:` и base64url без выравнивания от JSON. Ключ без роли body - ключ приложения со всеми правами: с робота его можно считать, поэтому он не принимается.
bool parsePairing(const std::string& key, Pairing& out, std::string& error);

bool parseEndpoint(const std::string& url, Endpoint& out);

/// Отпечаток - SHA-256 сертификата сервера; разделители и регистр не важны, как и у остальных клиентов Симы.
bool parseFingerprint(const std::string& text, uint8_t out[32]);

std::string percentEncode(const std::string& text);

}  // namespace sima
