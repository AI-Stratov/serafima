// Тексты состояния и перенос строк.
#include "captions.h"

namespace sima {

namespace {

size_t nextChar(const std::string& s, size_t at) {
    ++at;
    while (at < s.size() && (static_cast<uint8_t>(s[at]) & 0xC0) == 0x80) ++at;
    return at;
}

void wrapParagraph(const std::string& text, int width, const std::function<int(const std::string&)>& measure,
                   std::vector<std::string>& out) {
    std::string line;
    size_t at = 0;
    while (at < text.size()) {
        size_t end = text.find(' ', at);
        if (end == std::string::npos) end = text.size();
        std::string word = text.substr(at, end - at);
        at = end + 1;
        if (word.empty()) continue;
        std::string joined = line.empty() ? word : line + " " + word;
        if (measure(joined) <= width) {
            line = joined;
            continue;
        }
        if (!line.empty()) out.push_back(line);
        line.clear();
        for (size_t c = 0; c < word.size();) {
            size_t n = nextChar(word, c);
            std::string more = line + word.substr(c, n - c);
            if (!line.empty() && measure(more) > width) {
                out.push_back(line);
                line = word.substr(c, n - c);
            } else {
                line = more;
            }
            c = n;
        }
    }
    if (!line.empty()) out.push_back(line);
}

}  // namespace

std::string linkLine(Link link) {
    switch (link) {
        case Link::NoWifi: return "Ищу Wi-Fi";
        case Link::Connecting: return "Нет связи";
        case Link::Online: return "На связи";
        case Link::Rejected: return "Ключ не подошёл. Держи палец на экране - откроется настройка";
        case Link::WrongServer: return "Отпечаток сервера не совпал с ключом";
    }
    return "";
}

bool linkBroken(Link link) {
    return link == Link::Rejected || link == Link::WrongServer;
}

std::vector<std::string> wrap(const std::string& text, int width, const std::function<int(const std::string&)>& measure) {
    std::vector<std::string> out;
    size_t at = 0;
    while (at <= text.size()) {
        size_t end = text.find('\n', at);
        if (end == std::string::npos) end = text.size();
        wrapParagraph(text.substr(at, end - at), width, measure, out);
        at = end + 1;
    }
    return out;
}

}  // namespace sima
