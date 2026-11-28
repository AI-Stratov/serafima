// Надписи на экране тела: состояние связи и перенос строк.
#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace sima {

enum class Link : uint8_t { NoWifi, Connecting, Online, Rejected, WrongServer };

std::string linkLine(Link link);

/// Ошибка - то, что владельцу надо исправить самому; остальное проходит без него.
bool linkBroken(Link link);

/// Перенос по словам; `\n` - обязательный перенос, слово шире строки режется по символам UTF-8.
std::vector<std::string> wrap(const std::string& text, int width, const std::function<int(const std::string&)>& measure);

}  // namespace sima
