// Настройка тела без клавиатуры: своя точка доступа и страница для Wi-Fi и ключа подключения.
#pragma once

#include <Arduino.h>

#include "settings.h"

namespace portal {

/// Пароль точки доступа виден только на экране тела: настроить его может лишь тот, кто стоит рядом. После сохранения тело перезагружается.
[[noreturn]] void run(const Settings& current, const String& reason);

}  // namespace portal
