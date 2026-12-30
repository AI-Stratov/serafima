import type {DiagnosticEntry} from './types';

interface StructuredError {
  readonly code?: unknown;
  readonly message?: unknown;
}

const MAX_LOCAL_DIAGNOSTICS = 40;
const localDiagnostics: DiagnosticEntry[] = [];
let diagnosticReporter: ((source: string, code: string, detail: string) => void) | null = null;

export function setDiagnosticReporter(
  reporter: ((source: string, code: string, detail: string) => void) | null,
): void {
  diagnosticReporter = reporter;
}

export function getLocalDiagnostics(): readonly DiagnosticEntry[] {
  return localDiagnostics;
}

export function clearLocalDiagnostics(): void {
  localDiagnostics.length = 0;
}

const CODE_MESSAGES: Readonly<Record<string, string>> = {
  autostart_failed: 'Не удалось изменить запуск при входе в систему',
  unsupported_view: 'Для этой формы нужна более новая версия приложения.',
  prefs_io: 'Не удалось сохранить настройки на этом Mac',
  invalid_hotkey: 'Выбери другое сочетание клавиш',
  invalid_theme: 'Выбери одну из доступных тем оформления',
  invalid_theme_surface: 'Выбери стиль платформы из списка',
  invalid_theme_palette: 'Выбери палитру из списка',
  theme_unavailable: 'Палитра больше недоступна. Обнови список и выбери другую.',
  theme_duplicate_id: 'В папке тем несколько файлов с одинаковым id. Укажи разные id и обнови список.',
  theme_catalog_unreadable: 'Не удалось прочитать папку тем или файл в ней. Проверь права доступа и обнови список.',
  invalid_theme_json: 'Не удалось прочитать JSON темы. Проверь формат файла.',
  invalid_theme_id: 'Для id темы используй строчные латинские буквы, цифры, дефис или подчёркивание.',
  invalid_theme_name: 'Укажи короткое название темы в поле name.',
  invalid_theme_token: 'В файле темы есть недопустимое значение оформления.',
  theme_too_large: 'Файл темы превышает допустимый размер.',
  theme_readonly: 'Эта тема доступна только для чтения.',
  themes_io: 'Не удалось изменить файлы тем. Проверь доступ к папке тем.',
  themes_open_failed: 'Не удалось открыть папку тем.',
  invalid_url: 'Проверь адрес ссылки',
  forbidden_url: 'Можно открыть только ссылку на веб-страницу',
  open_url_failed: 'Не удалось открыть ссылку в браузере',
  mic_unavailable: 'Проверь устройство ввода и доступ к микрофону в настройках macOS',
  mic_busy: 'Микрофон уже используется - дождись окончания записи',
  mic_muted: 'Микрофон выключен - проверь настройки ввода',
  mic_not_recording: 'Запись уже остановлена',
  mic_timeout: 'Время записи истекло - начни новую запись',
  mic_too_short: 'Запись слишком короткая - подержи кнопку дольше',
  bad_audio: 'Не удалось прочитать запись - попробуй записать ещё раз',
  desktop_unavailable: 'Открой Серафиму через значок в строке меню',
  unauthorized: 'Сервис отклонил ключ доступа - проверь токен в настройках',
  access_denied: 'У токена недостаточно прав для этого действия',
  forbidden: 'Недостаточно прав для этого действия',
  not_found: 'Объект не найден - возможно, его удалили или перенесли',
  not_configured: 'Сначала настрой подключение к источнику',
  invalid_credential: 'Проверь формат токена GitLab',
  credential_unavailable: 'Не удалось прочитать токен GitLab',
  rate_limited: 'Слишком много запросов - подожди минуту и повтори',
  transport_configuration: 'Проверь адрес сервера и настройки сертификата',
  transport_error: 'Не удалось связаться с сервисом - проверь подключение',
  unavailable: 'Сервис временно недоступен - попробуй позже',
  invalid_response: 'Сервис вернул неожиданный ответ - попробуй позже',
  response_too_large: 'Ответ сервиса слишком большой для обработки',
  bad_url: 'Проверь адрес источника в настройках',
  identity_mismatch: 'GitLab вернул данные другого запроса слияния',
  connection_changed: 'Подключение к GitLab изменилось - обнови данные',
  revision_changed: 'В GitLab появились новые изменения - обнови данные',
  revision_unavailable: 'Эта версия изменений в GitLab недоступна',
  incomplete_listing: 'GitLab вернул только часть данных - попробуй позже',
  invalid_pagination: 'Не удалось прочитать следующую страницу GitLab',
  pagination_changed: 'Список в GitLab обновился во время загрузки - повтори запрос',
  pagination_limit: 'Список в GitLab слишком велик для одного запроса',
  pipeline_changed: 'Статус сборки в GitLab изменился - обнови данные',
  seed_unavailable: 'Не удалось получить исходные данные из GitLab',
  watch_changed: 'Настройки наблюдения изменились - обнови данные',
  bad_mr_url: 'Укажи ссылку на запрос слияния в подключённом GitLab',
  revision_preparing: 'GitLab ещё готовит изменения - проверь чуть позже',
  snapshot_too_large: 'Изменения в GitLab слишком велики для одного анализа',
  snapshot_storage_error: 'Не удалось сохранить данные для анализа изменений',
  stackchan_tls_config: 'Проверь сертификат и ключ сервера Стакчана',
  telegram_auth_failed: 'Сессия Telegram истекла - подключи аккаунт заново',
  telegram_not_configured: 'Сначала подключи аккаунт Telegram',
  telegram_chat_not_allowed: 'Разреши этот чат в настройках Telegram',
  telegram_backend_unavailable: 'Сервис подключения Telegram недоступен',
  telegram_unavailable: 'Telegram временно недоступен',
  sentry_auth_failed: 'Sentry отклонил токен доступа',
  sentry_auth_redirect: 'Sentry перенаправил на страницу входа - проверь подключение',
  sentry_access_denied: 'Недостаточно прав в Sentry',
  sentry_rate_limited: 'Sentry ограничил частоту запросов - попробуй позже',
  sentry_not_found: 'Инцидент в Sentry не найден',
  sentry_not_configured: 'Сначала настрой подключение Sentry',
  sentry_unavailable: 'Sentry временно недоступен',
  sentry_timeout: 'Sentry не ответил вовремя',
  sentry_bad_response: 'Не удалось прочитать ответ Sentry',
  sentry_response_too_large: 'Ответ Sentry слишком велик',
  sentry_write_disabled: 'Для Sentry доступно только чтение',
  feedback_loop_rejected: 'Эту запись нельзя повторно использовать как источник для памяти',
  trust_tier_rejected: 'У источника недостаточно прав для записи в память',
  idempotency_conflict: 'Параметры запроса изменились - обнови данные перед повтором',
  rewrite_failed: 'Не удалось пересобрать черновик - попробуй снова',
  rewrite_unavailable: 'Пересборка черновика сейчас недоступна',
  hello_rejected: 'Ответил другой сервер Серафимы - проверь настройки подключения',
  wrong_server: 'Ответил другой сервер Серафимы - проверь настройки подключения',
  unsupported_server: 'Версия сервера не совместима с этой версией клиента',
  connection_failed: 'Не удалось подключиться к серверу. Проверь адрес и ключ доступа',
  disconnected: 'Нет связи с сервером - проверь подключение',
  offline: 'Нет связи с сервером - проверь подключение',
  timeout: 'Сервер не ответил вовремя - попробуй ещё раз',
  request_timeout: 'Сервер не ответил вовремя - попробуй ещё раз',
  gateway_timeout: 'Сервер не ответил вовремя - попробуй ещё раз',
  bad_frame: 'Сбой обмена с сервером - попробуй повторить через пару секунд',
  bad_response: 'Сервер вернул неожиданный ответ - попробуй повторить действие',
  bad_catalog: 'Не удалось обновить список возможностей сервера',
  catalog_too_large: 'Ответ сервера слишком большой - попробуй обновить клиент',
  catalog_required: 'Связь с сервером ещё устанавливается - повтори через секунду',
  stale_host_epoch: 'Сервер перезапустился - повтори действие',
  stale_catalog_revision: 'Настройки сервера обновились - повтори действие',
  stale_catalog: 'Настройки подключений изменились. Открой форму снова.',
  stale_revision: 'Настройки изменились параллельно - данные обновлены, сохрани ещё раз',
  outcome_unknown: 'Связь прервалась во время сохранения - проверь статус перед повтором',
  actor_down: 'Канал связи перезапускается - попробуй ещё раз',
  request_id_conflict: 'Запрос уже выполнялся с другими параметрами - повтори действие',
  input_id_conflict: 'Это сообщение уже отправлялось - попробуй заново',
  in_progress: 'Действие уже выполняется - подожди завершения',
  confirmation_required: 'Сначала проверь черновик и подтверди отправку',
  preview_token_invalid: 'Черновик не найден на сервере - собери его заново',
  preview_token_expired: 'Черновик устарел - обнови превью перед отправкой',
  preview_token_consumed: 'Этот черновик уже был отправлен или отменён',
  content_hash_mismatch: 'Текст черновика изменился - обнови превью перед отправкой',
  bad_request: 'Проверь заполненные поля и повтори действие',
  unsupported: 'Это действие пока не поддерживается для выбранного источника',
  gitlab_auth_failed: 'GitLab отклонил токен доступа - проверь права и срок действия токена',
  gitlab_auth_redirect: 'GitLab перенаправил на страницу входа - проверь адрес и токен',
  gitlab_access_denied: 'Недостаточно прав в GitLab для этого действия',
  gitlab_timeout: 'GitLab не ответил вовремя - проверь доступность сервера',
  gitlab_rate_limited: 'GitLab временно ограничил частоту запросов - подожди минуту',
  gitlab_unavailable: 'GitLab временно недоступен - проверь подключение в настройках',
  jira_auth_failed: 'Jira отклонила токен доступа - проверь права и срок действия токена',
  confluence_auth_failed: 'Confluence отклонил токен доступа - проверь права и срок действия токена',
  stt_auth_failed: 'Сервис распознавания речи отклонил токен доступа',
  tts_auth_failed: 'Сервис озвучки отклонил токен доступа',
  jira_auth_redirect: 'Jira перенаправила на страницу входа - проверь адрес и токен доступа',
  confluence_auth_redirect: 'Confluence перенаправил на страницу входа - проверь адрес и токен',
  stt_auth_redirect: 'Сервис распознавания перенаправил запрос - проверь адрес сервиса распознавания',
  tts_auth_redirect: 'Сервис озвучки перенаправил запрос - проверь адрес сервиса озвучки',
  jira_access_denied: 'Недостаточно прав в Jira для этого действия',
  confluence_access_denied: 'Недостаточно прав в Confluence для чтения страницы',
  jira_tls_config: 'Не удалось прочитать PEM-сертификат CA для Jira на сервере',
  confluence_tls_config: 'Не удалось прочитать PEM-сертификат CA для Confluence на сервере',
  gitlab_tls_config: 'Не удалось прочитать PEM-сертификат CA для GitLab на сервере',
  stackchan_listener_failed: 'Не удалось занять порт WebSocket Стакчана - выбери другой порт',
  jira_timeout: 'Jira не ответила вовремя - проверь доступность сервера',
  confluence_timeout: 'Confluence не ответил вовремя - проверь доступность сервера',
  stt_timeout: 'Сервис распознавания речи не ответил вовремя',
  tts_timeout: 'Сервис озвучки не ответил вовремя',
  jira_unavailable: 'Jira временно недоступна - проверь подключение в настройках',
  confluence_unavailable: 'Confluence временно недоступен - проверь подключение в настройках',
  stt_unavailable: 'Сервис распознавания речи недоступен',
  tts_unavailable: 'Сервис озвучки недоступен',
  jira_rate_limited: 'Jira временно ограничила частоту запросов - подожди минуту',
  confluence_rate_limited: 'Confluence временно ограничил частоту запросов - подожди минуту',
};

const TECHNICAL_PATTERNS: ReadonlyArray<readonly [RegExp, string]> = [
  [
    /hello:\s*server_id\b|server_id\s+['"]?[\w-]+['"]?\s*(?:вместо|ожидается)/i,
    'Ответил другой сервер Серафимы - проверь привязку подключения',
  ],
  [
    /hello:\s*(?:протокол|первый кадр|нет feature)|подпротокол/i,
    'Сервер не поддерживает протокол этой версии Серафимы',
  ],
  [
    /\btls\s*pin\b|\bpeer\s+certificate\b|\binvalid\s+certificate\b|\bssl\s+handshake\b|\bwebpki\b|\brustls\b|CERTIFICATE_VERIFY_FAILED/i,
    'Не удалось подтвердить TLS-сертификат сервера',
  ],
  [
    /\brpc_id\b|кадр не разобран|ok без result|ошибка без кода|ответ не объект/i,
    'Сбой обмена с сервером - попробуй повторить действие',
  ],
  [
    /host_epoch|catalog_revision|expected_resource_revision/i,
    'Состояние сервера обновилось - попробуй повторить действие',
  ],
  [
    /preview_token|content_hash/i,
    'Черновик устарел или изменился - обнови превью перед отправкой',
  ],
  [
    /timed?\s*out|deadline\s+exceeded|ETIMEDOUT|timeout\s+expired|таймаут/i,
    'Сервер не ответил вовремя - попробуй ещё раз',
  ],
  [
    /transport actor|соединение закрыто|запись (?:ui|pong) не подтверждена|^connect:|ECONNREFUSED|ECONNRESET|ENOTFOUND|Connection refused|broken pipe|network unreachable|No route to host|tungstenite|^offline$/i,
    'Нет связи с сервером - проверь подключение',
  ],
  [
    /\bHTTP\s*401\b|\b401\s+Unauthorized\b/i,
    'Токен доступа не подошёл - проверь настройки подключения',
  ],
  [
    /\bHTTP\s*403\b|\b403\s+Forbidden\b/i,
    'Недостаточно прав для этого действия',
  ],
  [
    /\bHTTP\s*404\b|\b404\s+Not\s+Found\b/i,
    'Объект не найден - возможно, его удалили или перенесли',
  ],
  [
    /\bHTTP\s*429\b|Too Many Requests/i,
    'Слишком много запросов - подожди минуту и повтори',
  ],
  [
    /\bHTTP\s*50[0234]\b|Bad Gateway|Service Unavailable|Internal Server Error/i,
    'Сервис временно недоступен - попробуй чуть позже',
  ],
  [
    /Traceback|panicked at|serde|EOF while parsing|invalid type:|missing field|os error \d+/i,
    'Произошёл внутренний сбой - попробуй повторить действие',
  ],
];

function extractParts(err: unknown): {code: string; message: string} {
  if (err && typeof err === 'object') {
    const obj = err as StructuredError;
    const code = typeof obj.code === 'string' ? obj.code.trim() : '';
    if (code || typeof obj.message === 'string') {
      return {code, message: typeof obj.message === 'string' ? obj.message.trim() : ''};
    }
  }
  if (err instanceof Error) {
    return {code: '', message: err.message.trim()};
  }
  return {code: '', message: String(err ?? '').trim()};
}

function sanitizeForDiagnostic(raw: string): string {
  const redacted = raw
    .replace(/\b(?:https?|wss?|postgres(?:ql)?):\/\/[^\s"'<>]+/gi, '[address]')
    .replace(/\b(?:Bearer|Basic)\s+[^\s"',;]+/gi, '[redacted]')
    .replace(/(["']?(?:[\w-]*(?:token|secret|password|session|api[_-]?key)|authorization|cookie|set-cookie)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi, '$1[redacted]')
    .replace(/\b(?:glpat[-]|sentry[us]_|sntrys_|gh[pousr]_|xox[baprs]-)[\w-]+|\b\d{6,}:\w[\w-]{20,}|\beyJ[\w-]+\.[\w-]+\.[\w-]+/g, '[redacted]')
    .trim();
  return redacted.length > 400 ? `${redacted.slice(0, 400)}...` : redacted;
}

function logTechnicalDiagnostic(code: string, rawMessage: string, source = 'tray'): void {
  const detail = sanitizeForDiagnostic(rawMessage);
  const cleanCode = /^[a-z][a-z0-9_]{0,63}$/.test(code) ? code : 'transport_error';
  if (localDiagnostics.length >= MAX_LOCAL_DIAGNOSTICS) {
    localDiagnostics.shift();
  }
  localDiagnostics.push({
    ts_ms: Date.now(),
    source,
    code: cleanCode,
    detail,
  });
  diagnosticReporter?.(source, cleanCode, detail);
  if (typeof console !== 'undefined' && typeof console.warn === 'function') {
    console.warn('[serafima-tray]', cleanCode, detail);
  }
}

export function isTransientDisconnectError(err: unknown): boolean {
  const {code, message} = extractParts(err);
  if (code === 'disconnected') {
    return !/\btls\s*pin\b|server_id/i.test(message);
  }
  return /^(?:соединение закрыто|запись (?:ui|pong) не подтверждена)/i.test(message);
}

function messageForCode(code: string): string | undefined {
  return Object.prototype.hasOwnProperty.call(CODE_MESSAGES, code) ? CODE_MESSAGES[code] : undefined;
}

export function formatError(err: unknown): string {
  const {code, message} = extractParts(err);
  const label = messageForCode(code) || messageForCode(message);
  logTechnicalDiagnostic(code || (label ? message : ''), message);
  if (label) return label;
  return TECHNICAL_PATTERNS.find(([pattern]) => pattern.test(message))?.[1]
    ?? 'Не удалось выполнить действие - попробуй ещё раз';
}

export function formatDegradedReason(reason: string | null | undefined): string | null {
  const trimmed = reason?.trim();
  if (!trimmed) return null;
  const label = messageForCode(trimmed);
  logTechnicalDiagnostic(label ? trimmed : 'degraded_reason', trimmed, 'source');
  return label ?? TECHNICAL_PATTERNS.find(([pattern]) => pattern.test(trimmed))?.[1]
    ?? 'Источник временно недоступен - проверь настройки подключения';
}
