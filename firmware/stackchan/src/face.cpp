// Лицо на экране: поза из кадров, её покачивание и мелкие анимации, вставки моргания, взгляда и рта, надпись в пузыре.
#include "face.h"

#include <M5Unified.h>
#include <esp_memory_utils.h>

#include <cmath>
#include <cstring>
#include <string>
#include <vector>

#include "badge.h"
#include "captions.h"
#include "mien.h"

namespace face {

namespace {

struct Layer {
    const uint8_t* png = nullptr;
    uint32_t size = 0;
    int16_t x = 0, y = 0, w = 0, h = 0;
};

/// Сдвиг всего кадра парами dx, dy на равных долях периода.
struct Motion {
    const int8_t* steps = nullptr;
    uint16_t count = 0;
    uint16_t periodMs = 0;
};

struct Loop {
    const Layer* frames;
    uint16_t count;
    uint16_t periodMs;
};

struct Frames {
    sima::Face face;
    Layer base, blink, mouth, front;
    Motion motion;
    const Loop* loops;
    uint8_t loopCount;
};

#include "face_frames.inc"

const int kWidth = 320;
const int kHeight = 240;
const uint32_t kTickMs = 80;
const size_t kMaxLoops = 8;
const int kBubbleMargin = 8;
const int kBubblePad = 7;
const int kLineHeight = 18;
const int kTail = 8;
const size_t kMaxLines = 3;
const size_t kMaxLinesSideways = 5;
/// Цвет холста повёрнутой надписи, который не накладывается на экран.
const uint32_t kKey = 0xFF00FF;
const uint32_t kInk = 0x001D41;
const int kBadgeRadius = 14;
const int kBadgeMargin = 6;
/// Цвет счётчика как у клиента на маке: не красный, красным в лице бывает только ошибка.
const uint32_t kBadgeFill = 0x2377C7;
const uint32_t kErrorBorder = 0xD42B2B;

/// Что сейчас на экране: если ничего не поменялось, кадр не перерисовывается.
struct Shown {
    sima::Frame frame;
    int8_t dx = 0, dy = 0;
    uint8_t loops[kMaxLoops] = {};
    bool text = false;
    uint8_t badge = 0;

    bool operator==(const Shown& o) const {
        return frame == o.frame && dx == o.dx && dy == o.dy && text == o.text && badge == o.badge &&
               memcmp(loops, o.loops, sizeof(loops)) == 0;
    }
};

/// Позы и вставки, распакованные при старте в PSRAM: смена позы и моргание - только копирование готовых точек. Точки в порядке байтов холста M5GFX.
struct Cache {
    lgfx::swap565_t* base = nullptr;
    lgfx::swap565_t* blink = nullptr;
    lgfx::swap565_t* mouth = nullptr;
    lgfx::swap565_t* front = nullptr;
    lgfx::swap565_t** loops[kMaxLoops] = {};
};

M5Canvas screen(&M5.Display);
Cache cache[sizeof(kFrames) / sizeof(kFrames[0])];
bool reactionOwn = false;
sima::Mien mien;
/// false - холсты не легли в PSRAM: лицо рисуется прямо на экран и не оживает, чтобы не отнять у TLS внутреннюю память.
bool canvas = false;
const Frames* frames = nullptr;
bool drawnOnce = false;
Shown shown;
bool animate = false;
uint8_t level = 0;
uint8_t litLevel = 255;
bool dark = false;
String text;
bool textError = false;
bool textChanged = true;
sima::TextTurn turn_ = sima::TextTurn::None;
M5Canvas turned_;
bool turnDirty = true;
uint32_t unread_ = 0;
M5Canvas badge_;
uint8_t badgeDrawn = 0;
bool marked = false;
uint32_t markedMs = 0;

uint32_t rgb(lgfx::LovyanGFX& d, uint32_t c) {
    return d.color888(c >> 16, (c >> 8) & 0xFF, c & 0xFF);
}

size_t indexOf(sima::Face f) {
    for (size_t i = 0; i < sizeof(kFrames) / sizeof(kFrames[0]); ++i) {
        if (kFrames[i].face == f) return i;
    }
    return 0;
}

const Frames* find(sima::Face f) {
    return &kFrames[indexOf(f)];
}

void* psram(size_t bytes) {
    return heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

/// PNG разбирается в буфер через холст-обёртку: сам холст своей памяти не держит.
bool unpack(lgfx::swap565_t*& out, const Layer& l) {
    if (!l.png) return true;
    out = static_cast<lgfx::swap565_t*>(psram(static_cast<size_t>(l.w) * l.h * 2));
    if (!out) return false;
    M5Canvas wrap;
    wrap.setColorDepth(16);
    wrap.setBuffer(out, l.w, l.h, 16);
    return wrap.drawPng(l.png, l.size, 0, 0);
}

bool unpackAll() {
    for (size_t i = 0; i < sizeof(kFrames) / sizeof(kFrames[0]); ++i) {
        const Frames& fr = kFrames[i];
        Cache& c = cache[i];
        if (!unpack(c.base, fr.base) || !unpack(c.blink, fr.blink) || !unpack(c.mouth, fr.mouth) || !unpack(c.front, fr.front)) return false;
        for (size_t k = 0; k < fr.loopCount && k < kMaxLoops; ++k) {
            c.loops[k] = static_cast<lgfx::swap565_t**>(heap_caps_calloc(fr.loops[k].count, sizeof(lgfx::swap565_t*), MALLOC_CAP_SPIRAM));
            if (!c.loops[k]) return false;
            for (size_t f = 0; f < fr.loops[k].count; ++f) {
                if (!unpack(c.loops[k][f], fr.loops[k].frames[f])) return false;
            }
        }
    }
    return true;
}

uint16_t phase(uint32_t t, uint16_t periodMs, uint16_t count) {
    if (!periodMs || !count) return 0;
    return static_cast<uint16_t>((t % periodMs) * count / periodMs);
}

void paste(const lgfx::swap565_t* px, const Layer& l, int ox, int oy) {
    if (px) screen.pushImage(l.x + ox, l.y + oy, l.w, l.h, px);
}

/// Пузырь как у клиента на маке: белый, тёмная рамка, хвостик к Симе; красная рамка - только у ошибки. Рисуется в точке `x`, `y` шириной `w` и высотой `h`.
void paintBubble(lgfx::LovyanGFX& d, int x, int y, int w, int h, const std::vector<std::string>& lines) {
    uint32_t border = rgb(d, textError ? kErrorBorder : kInk);
    int cx = x + w / 2;
    d.fillTriangle(cx - kTail - 2, y + 1, cx + kTail + 2, y + 1, cx, y - kTail - 2, border);
    d.fillRoundRect(x, y, w, h, 10, border);
    d.fillRoundRect(x + 2, y + 2, w - 4, h - 4, 8, TFT_WHITE);
    d.fillTriangle(cx - kTail, y + 2, cx + kTail, y + 2, cx, y - kTail + 1, TFT_WHITE);
    d.setTextColor(rgb(d, kInk));
    d.setTextDatum(textdatum_t::top_center);
    for (size_t i = 0; i < lines.size(); ++i) {
        d.drawString(lines[i].c_str(), cx, y + kBubblePad + 1 + static_cast<int>(i) * kLineHeight);
    }
}

/// Повёрнутый пузырь рисуется один раз в свой холст и дальше только накладывается: пока не сменились текст и поворот, холст тот же.
bool rotatedBubble(lgfx::LovyanGFX& d, const std::vector<std::string>& lines, int w, int h, int frameH) {
    int sh = h + kTail + 2;
    if (turnDirty) {
        turnDirty = false;
        turned_.deleteSprite();
        turned_.setPsram(true);
        turned_.setColorDepth(16);
        if (!turned_.createSprite(w, sh)) return false;
        turned_.fillScreen(rgb(turned_, kKey));
        turned_.setFont(&fonts::efontCN_16);
        paintBubble(turned_, 0, kTail + 2, w, h, lines);
    }
    if (!turned_.getBuffer()) return false;
    float angle = sima::turnAngle(turn_);
    float lift = frameH / 2.0f - kBubbleMargin - sh / 2.0f;
    float rad = angle * 3.14159265f / 180.0f;
    turned_.pushRotateZoom(&d, kWidth / 2.0f - lift * sinf(rad), kHeight / 2.0f + lift * cosf(rad), angle, 1.0f, 1.0f, rgb(turned_, kKey));
    return true;
}

/// Надпись внизу экрана, а если тело лежит - внизу того, что для читающего низ: повёрнутые строки переносятся по ширине повёрнутого кадра.
void bubble(lgfx::LovyanGFX& d) {
    if (!text.length()) return;
    d.setFont(&fonts::efontCN_16);
    bool sideways = turn_ == sima::TextTurn::Cw90 || turn_ == sima::TextTurn::Ccw90;
    int frameW = sideways ? kHeight : kWidth;
    int frameH = sideways ? kWidth : kHeight;
    int inner = frameW - 2 * (kBubbleMargin + kBubblePad);
    auto lines = sima::wrap(text.c_str(), inner, [&d](const std::string& s) { return d.textWidth(s.c_str()); });
    size_t most = sideways ? kMaxLinesSideways : kMaxLines;
    if (lines.size() > most) lines.resize(most);
    int h = static_cast<int>(lines.size()) * kLineHeight + 2 * kBubblePad;
    int w = frameW - 2 * kBubbleMargin;
    if (turn_ != sima::TextTurn::None && rotatedBubble(d, lines, w, h, frameH)) return;
    int ww = kWidth - 2 * kBubbleMargin;
    paintBubble(d, kBubbleMargin, kHeight - kBubbleMargin - h, ww, h, lines);
}

void paintBadge(lgfx::LovyanGFX& d, int cx, int cy, const std::string& label) {
    d.fillCircle(cx, cy, kBadgeRadius, rgb(d, kBadgeFill));
    d.setFont(&fonts::efontCN_16);
    d.setTextColor(TFT_WHITE);
    d.setTextDatum(textdatum_t::middle_center);
    d.drawString(label.c_str(), cx, cy);
}

/// Кружок с числом в правом верхнем углу того, что видит читающий: цифры повёрнуты вместе с надписью. Поворот - через небольшой холст в PSRAM, не нашлось места - кружок рисуется прямо и только прямо.
void badge(lgfx::LovyanGFX& d, uint8_t shown) {
    if (!shown) return;
    std::string label = sima::badgeLabel(shown);
    sima::BadgeSpot spot = sima::badgeSpot(turn_, kWidth, kHeight, kBadgeRadius, kBadgeMargin);
    if (turn_ != sima::TextTurn::None) {
        int side = 2 * kBadgeRadius + 2;
        if (badgeDrawn != shown || !badge_.getBuffer()) {
            badge_.deleteSprite();
            badge_.setPsram(true);
            badge_.setColorDepth(16);
            if (badge_.createSprite(side, side)) {
                badge_.fillScreen(rgb(badge_, kKey));
                paintBadge(badge_, side / 2, side / 2, label);
                badgeDrawn = shown;
            }
        }
        if (badge_.getBuffer()) {
            badge_.pushRotateZoom(&d, spot.x, spot.y, spot.angle, 1.0f, 1.0f, rgb(badge_, kKey));
            return;
        }
    }
    paintBadge(d, static_cast<int>(spot.x + 0.5f), static_cast<int>(spot.y + 0.5f), label);
}

Shown wanted(const sima::Frame& f, uint32_t nowMs) {
    Shown s;
    s.frame = f;
    s.text = text.length() > 0;
    s.badge = sima::badgeShown(unread_, level);
    const Frames* fr = find(f.face);
    if (!canvas) s.frame.blink = s.frame.mouth = s.frame.front = false;
    if (!animate || !canvas) return s;
    uint32_t t = nowMs - nowMs % kTickMs;
    if (fr->motion.count) {
        uint16_t i = phase(t, fr->motion.periodMs, fr->motion.count);
        s.dx = fr->motion.steps[i * 2];
        s.dy = fr->motion.steps[i * 2 + 1];
    }
    for (size_t i = 0; i < fr->loopCount && i < kMaxLoops; ++i) {
        s.loops[i] = static_cast<uint8_t>(phase(t, fr->loops[i].periodMs, fr->loops[i].count));
    }
    return s;
}

void drawStill(const Shown& s) {
    M5.Display.drawPng(frames->base.png, frames->base.size, -kPad, -kPad);
    badge(M5.Display, s.badge);
    bubble(M5.Display);
}

void draw(const Shown& s) {
    frames = find(s.frame.face);
    if (!canvas) return drawStill(s);
    const Cache* current = &cache[indexOf(s.frame.face)];
    uint32_t start = micros();
    int ox = s.dx - kPad, oy = s.dy - kPad;
    screen.pushImage(ox, oy, kFrameWidth, kFrameHeight, current->base);
    for (size_t i = 0; i < frames->loopCount && i < kMaxLoops; ++i) {
        paste(current->loops[i][s.loops[i]], frames->loops[i].frames[s.loops[i]], ox, oy);
    }
    if (s.frame.front) paste(current->front, frames->front, ox, oy);
    if (s.frame.blink) paste(current->blink, frames->blink, ox, oy);
    if (s.frame.mouth) paste(current->mouth, frames->mouth, ox, oy);
    badge(screen, s.badge);
    bubble(screen);
    uint32_t composed = micros();
    screen.pushSprite(0, 0);
    M5.Display.waitDMA();
    if (marked) {
        uint32_t done = micros();
        Serial.printf("лицо: событие -> экран %lu мс (сборка %lu мс, вывод %lu мс)\n",
                      static_cast<unsigned long>(millis() - markedMs), static_cast<unsigned long>((composed - start) / 1000),
                      static_cast<unsigned long>((done - composed) / 1000));
    }
}

/// Погашенный экран не рисуется и спит сам: в простое ночью работает только связь.
bool light(uint32_t nowMs) {
    uint8_t want = sima::screenNow(level, text.length() > 0, reactionOwn && mien.reacting(nowMs));
    if (want == 0) {
        if (!dark) {
            M5.Display.setBrightness(0);
            M5.Display.sleep();
            dark = true;
            litLevel = 0;
        }
        return false;
    }
    if (dark) {
        M5.Display.wakeup();
        dark = false;
        drawnOnce = false;
    }
    if (want != litLevel) {
        M5.Display.setBrightness(want);
        litLevel = want;
    }
    return true;
}

}  // namespace

void begin() {
    screen.setPsram(true);
    screen.setColorDepth(16);
    if (psramFound()) screen.createSprite(kWidth, kHeight);
    uint32_t start = millis();
    canvas = esp_ptr_external_ram(screen.getBuffer()) && unpackAll();
    if (!canvas) {
        screen.deleteSprite();
        for (size_t i = 0; i < sizeof(kFrames) / sizeof(kFrames[0]); ++i) {
            Cache& c = cache[i];
            for (auto* px : {c.base, c.blink, c.mouth, c.front}) free(px);
            for (size_t k = 0; k < kFrames[i].loopCount && k < kMaxLoops; ++k) {
                if (!c.loops[k]) continue;
                for (size_t f = 0; f < kFrames[i].loops[k].count; ++f) free(c.loops[k][f]);
                free(c.loops[k]);
            }
            c = Cache{};
        }
        Serial.println("лицо: PSRAM нет или не хватило, лицо без анимаций");
        return;
    }
    Serial.printf("лицо: кадры распакованы за %lu мс, PSRAM свободно %u\n", static_cast<unsigned long>(millis() - start),
                  static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)));
    screen.fillScreen(rgb(screen, kBackground));
}

void show(const sima::Look& look, uint32_t nowMs) {
    level = look.screen;
    animate = look.animate;
    mien.settle(look.face, look.lively, nowMs);
}

void talk(uint32_t chars, uint32_t nowMs) {
    mien.talk(chars, nowMs);
}

void speak(uint32_t ms, uint32_t nowMs) {
    mien.speak(ms, nowMs);
}

void hush() {
    mien.hush();
}

void react(sima::Face face, uint32_t ms, uint32_t nowMs, bool look, bool own) {
    mien.react(face, ms, nowMs, look);
    reactionOwn = own;
}

bool reactionOver(uint32_t nowMs) {
    return mien.reactionOver(nowMs);
}

void unread(uint32_t count) {
    unread_ = count;
}

void caption(const String& next, bool error) {
    if (next == text && error == textError) return;
    text = next;
    textError = error;
    textChanged = true;
    turnDirty = true;
}

void turn(sima::TextTurn next) {
    if (next == turn_) return;
    turn_ = next;
    textChanged = true;
    turnDirty = true;
}

void tick(uint32_t nowMs) {
    sima::Frame f = mien.at(nowMs);
    if (!light(nowMs)) return;
    Shown s = wanted(f, nowMs);
    if (drawnOnce && !textChanged && s == shown) {
        marked = false;
        return;
    }
    draw(s);
    marked = false;
    shown = s;
    drawnOnce = true;
    textChanged = false;
}

void mark(uint32_t atMs) {
    marked = true;
    markedMs = atMs;
}

}  // namespace face
