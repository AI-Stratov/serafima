// Точка доступа и страница настройки.
#include "portal.h"

#include <DNSServer.h>
#include <M5Unified.h>
#include <WebServer.h>
#include <WiFi.h>

#include "body.h"
#include "captions.h"
#include "gestures.h"
#include "pairing.h"
#include "power.h"

namespace portal {

namespace {

WebServer server(80);
DNSServer dns;
Settings settings;
String networks;

String escape(const String& text) {
    String out;
    for (size_t i = 0; i < text.length(); ++i) {
        char c = text[i];
        if (c == '&') out += "&amp;";
        else if (c == '<') out += "&lt;";
        else if (c == '>') out += "&gt;";
        else if (c == '"') out += "&quot;";
        else if (c == '\'') out += "&#39;";
        else out += c;
    }
    return out;
}

const char kStyle[] =
    "<meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
    "<style>body{font-family:-apple-system,sans-serif;max-width:32em;margin:1.5em auto;padding:0 1em;color:#222}"
    "label{display:block;margin-top:1em;font-weight:600}input,select,textarea{width:100%;box-sizing:border-box;"
    "font-size:1em;padding:.5em;margin-top:.3em}textarea{height:7em;font-family:monospace}"
    "button{margin-top:1.5em;font-size:1em;padding:.7em 1.5em}.hint{color:#666;font-size:.9em}"
    ".error{color:#b00020;margin-top:1em}</style>";

String page(const String& error) {
    String html = "<!doctype html><html lang='ru'><head>";
    html += kStyle;
    html += "<title>Тело Симы</title></head><body><h2>Тело Симы</h2>";
    if (error.length()) html += "<p class='error'>" + escape(error) + "</p>";
    html += "<form method='post' action='/save'>";
    html += "<label>Сеть Wi-Fi</label><input name='ssid' list='nets' value='" + escape(settings.ssid) + "'>";
    html += "<datalist id='nets'>" + networks + "</datalist>";
    html += "<p class='hint'>Тело работает только с Wi-Fi 2,4 ГГц.</p>";
    html += "<label>Пароль Wi-Fi</label><input name='pass' type='password' placeholder='";
    html += settings.password.length() ? "оставить прежний" : "";
    html += "'><label>Ключ подключения</label><textarea name='key' placeholder='";
    html += settings.key.length() ? "оставить прежний" : "serafima:...";
    html += "'></textarea><p class='hint'>Ключ тела печатает сервер: sudo serafima pair --body. Вставь строку целиком. "
            "Ключ из приложения сюда не вставляй: его можно считать с робота, а он даёт все права.</p>";
    html += "<button type='submit'>Сохранить</button></form>";
    html += "<p><a href='/service'>Голова, питание, проверка писка</a></p></body></html>";
    return html;
}

struct Note {
    const char* key;
    const char* text;
};

const Note kNotes[] = {
    {"free", "Голова свободна. Поверни её рукой: ровно вперёд, вниз до упора. Потом нажми «Запомнить»."},
    {"saved", "Записано. Голова встала по новым нулям: посмотри, ровно ли она смотрит."},
    {"silent", "Серва не ответила, ничего не записано."},
    {"far", "Положение слишком далеко от заводского, ничего не записано. Поверни голову ровно вперёд и вниз до упора и повтори."},
    {"nobody", "Серв не нашлось, голову держать нечем."},
    {"nopower", "Расширитель тела не ответил, питанием серв управлять нечем."},
    {"reset", "Нули вернулись к заводским, голова встала на место."},
    {"off", "Питание серв выключено."},
    {"on", "Питание серв включено."},
};

String note(const String& key) {
    for (const Note& n : kNotes) {
        if (key == n.key) return String("<p class='note'>") + n.text + "</p>";
    }
    return "";
}

void showService() {
    String html = "<!doctype html><html lang='ru'><head>";
    html += kStyle;
    html += "<style>.note{background:#eef6ee;padding:.6em;border-radius:4px}form{display:inline}</style>";
    html += "<title>Тело Симы</title></head><body><h2>Питание</h2>";
    html += note(server.arg("m"));
    html += "<p>" + power::status() + "</p>";
    html += "<p class='hint'>Заряд должен расти, пока робот стоит на USB. Строка с зарядом пишется и в журнал порта "
            "раз в минуту.</p>";
    html += "<h2>Голова ровно</h2><p>Нажми «Отпустить голову», поверни её рукой ровно вперёд и вниз до упора, "
            "потом нажми «Запомнить». Нули серв хранятся в самом роботе.</p>";
    html += "<form method='post' action='/head/free'><button>Отпустить голову</button></form> ";
    html += "<form method='post' action='/head/save'><button>Запомнить</button></form> ";
    html += "<form method='post' action='/head/reset'><button>Вернуть заводские</button></form>";
    html += "<h2>Писк</h2><p>Включи эту страницу, дай роботу постоять на USB и слушай. Если пищит, нажимай по одной "
            "и смотри, когда писк пропадает: «Отпустить голову» снимает усилие с серв, «Выключить питание серв» "
            "отключает их совсем.</p>";
    html += "<form method='post' action='/head/off'><button>Выключить питание серв</button></form> ";
    html += "<form method='post' action='/head/on'><button>Включить питание серв</button></form>";
    html += "<p class='hint'>Если писк не ушёл и с выключенными сервами, смени кабель или блок питания, потом попробуй "
            "без провода.</p>";
    html += "<p><a href='/'>Назад к настройке</a></p></body></html>";
    server.send(200, "text/html; charset=utf-8", html);
}

void backToService(const char* key) {
    server.sendHeader("Location", String("/service?m=") + key, true);
    server.send(303, "text/plain", "");
}

void headHome() {
    sima::Choreographer c;
    sima::HeadPose home{0, 0, 0};
    c.play(sima::Gesture::Home, false, true, 0);
    c.tick(0, home);
    body::torque(true);
    body::pose(home);
}

void headFree() {
    body::begin();
    if (!body::hasServos()) {
        backToService("nobody");
        return;
    }
    body::torque(false);
    backToService("free");
}

void headSave() {
    body::begin();
    switch (body::zeroHere()) {
        case body::Zero::NoAnswer:
            backToService("silent");
            return;
        case body::Zero::TooFar:
            backToService("far");
            return;
        case body::Zero::Saved:
            break;
    }
    headHome();
    backToService("saved");
}

void headReset() {
    body::begin();
    body::zeroReset();
    if (body::hasServos()) headHome();
    backToService("reset");
}

void servosOff() {
    body::begin();
    backToService(body::servoPower(false) ? "off" : "nopower");
}

void servosOn() {
    body::begin();
    backToService(body::servoPower(true) ? "on" : "nopower");
}

void showForm() {
    server.send(200, "text/html; charset=utf-8", page(""));
}

void save() {
    Settings next = settings;
    String ssid = server.arg("ssid");
    ssid.trim();
    if (ssid.length()) next.ssid = ssid;
    if (server.arg("pass").length()) next.password = server.arg("pass");
    String key = server.arg("key");
    key.trim();
    if (key.length()) next.key = key;
    String error;
    sima::Pairing pairing;
    std::string why;
    if (!next.ssid.length()) {
        error = "Укажи сеть Wi-Fi.";
    } else if (!next.key.length()) {
        error = "Вставь ключ подключения.";
    } else if (!sima::parsePairing(next.key.c_str(), pairing, why)) {
        error = why.c_str();
    }
    if (error.length()) {
        server.send(200, "text/html; charset=utf-8", page(error));
        return;
    }
    next.save();
    String html = "<!doctype html><html lang='ru'><head>";
    html += kStyle;
    html += "<title>Тело Симы</title></head><body><h2>Сохранено</h2>"
            "<p>Тело перезагружается и подключится к Симе. Эту сеть можно закрыть.</p></body></html>";
    server.send(200, "text/html; charset=utf-8", html);
    delay(1500);
    ESP.restart();
}

void redirect() {
    server.sendHeader("Location", "http://" + WiFi.softAPIP().toString() + "/", true);
    server.send(302, "text/plain", "");
}

void draw(const String& ssid, const String& password, const String& reason) {
    auto& d = M5.Display;
    d.setBrightness(255);
    d.fillScreen(TFT_BLACK);
    d.setTextColor(TFT_WHITE, TFT_BLACK);
    d.setFont(&fonts::efontCN_16);
    d.setTextDatum(textdatum_t::top_left);
    d.drawString("Настройка тела Симы", 8, 8);
    d.qrcode("WIFI:T:WPA;S:" + ssid + ";P:" + password + ";;", 8, 34, 132);
    int x = 152, y = 36;
    auto line = [&](const String& text, uint32_t color) {
        d.setTextColor(color, TFT_BLACK);
        d.drawString(text, x, y);
        y += 21;
    };
    line("1. Сеть Wi-Fi", TFT_WHITE);
    line(ssid, TFT_YELLOW);
    line("пароль " + password, TFT_YELLOW);
    line("или QR-код камерой", TFT_LIGHTGREY);
    line("2. Открой", TFT_WHITE);
    line("http://" + WiFi.softAPIP().toString(), TFT_YELLOW);
    if (!reason.length()) return;
    d.setTextColor(TFT_ORANGE, TFT_BLACK);
    auto lines = sima::wrap(reason.c_str(), d.width() - 16, [&](const std::string& s) { return d.textWidth(s.c_str()); });
    y = 176;
    for (const auto& l : lines) {
        if (y > d.height() - 18) break;
        d.drawString(l.c_str(), 8, y);
        y += 19;
    }
}

}  // namespace

void run(const Settings& current, const String& reason) {
    settings = current;
    WiFi.mode(WIFI_AP_STA);
    int found = WiFi.scanNetworks();
    for (int i = 0; i < found; ++i) networks += "<option value='" + escape(WiFi.SSID(i)) + "'>";
    WiFi.scanDelete();
    uint8_t mac[6];
    WiFi.macAddress(mac);
    char ssid[16];
    snprintf(ssid, sizeof(ssid), "Sima-%02X%02X", mac[4], mac[5]);
    char password[9];
    snprintf(password, sizeof(password), "%08lu", static_cast<unsigned long>(esp_random() % 100000000UL));
    WiFi.softAP(ssid, password);
    dns.start(53, "*", WiFi.softAPIP());
    server.on("/", HTTP_GET, showForm);
    server.on("/save", HTTP_POST, save);
    server.on("/service", HTTP_GET, showService);
    server.on("/head/free", HTTP_POST, headFree);
    server.on("/head/save", HTTP_POST, headSave);
    server.on("/head/reset", HTTP_POST, headReset);
    server.on("/head/off", HTTP_POST, servosOff);
    server.on("/head/on", HTTP_POST, servosOn);
    server.onNotFound(redirect);
    server.begin();
    draw(ssid, password, reason);
    for (;;) {
        dns.processNextRequest();
        server.handleClient();
        delay(5);
    }
}

}  // namespace portal
