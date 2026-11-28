// Свободная память в журнал: внутренняя куча нужна mbedTLS, большие буферы лица должны жить в PSRAM.
#pragma once

#include <Arduino.h>
#include <esp_heap_caps.h>

inline void heapReport(const char* when) {
    Serial.printf("память, %s: внутренняя %u (сплошной кусок %u), PSRAM %u\n", when,
                  static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL)),
                  static_cast<unsigned>(heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL)),
                  static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)));
}
