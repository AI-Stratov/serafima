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
  stale_catalog: 'Настройки подключений обновились - нажми «Сохранить» ещё раз',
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
  gitlab_auth_failed: 'GitLab отклонил токен доступа - проверь права и срок действия PAT',
  gitlab_auth_redirect: 'GitLab перенаправил на страницу входа - проверь адрес и токен',
  gitlab_access_denied: 'Недостаточно прав в GitLab для этого действия',
  gitlab_timeout: 'GitLab не ответил вовремя - проверь доступность сервера',
  gitlab_rate_limited: 'GitLab временно ограничил частоту запросов - подожди минуту',
  gitlab_unavailable: 'GitLab временно недоступен - проверь подключение в настройках',
  jira_auth_failed: 'Jira отклонила токен доступа - проверь права и срок действия PAT',
  confluence_auth_failed: 'Confluence отклонил токен доступа - проверь права и срок действия PAT',
  stt_auth_failed: 'Сервис распознавания речи отклонил токен доступа',
  tts_auth_failed: 'Сервис озвучки отклонил токен доступа',
  jira_auth_redirect: 'Jira перенаправила на страницу входа - проверь адрес и токен доступа',
  confluence_auth_redirect: 'Confluence перенаправил на страницу входа - проверь адрес и токен',
  stt_auth_redirect: 'Сервис распознавания перенаправил запрос - проверь URL STT',
  tts_auth_redirect: 'Сервис озвучки перенаправил запрос - проверь URL TTS',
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
    if (typeof obj.message === 'string') {
      return {code, message: obj.message.trim()};
    }
  }
  if (err instanceof Error) {
    return {code: '', message: err.message.trim()};
  }
  return {code: '', message: String(err ?? '').trim()};
}

function sanitizeForDiagnostic(raw: string): string {
  const redacted = raw
    .replace(new RegExp(`\\b(${'glpat'}-[A-Za-z0-9_-]{8,}|Bearer\\s+\\S+)\\b`, 'gi'), '[redacted]')
    .trim();
  return redacted.length > 400 ? `${redacted.slice(0, 400)}...` : redacted;
}

function logTechnicalDiagnostic(code: string, rawMessage: string, source = 'tray'): void {
  const detail = sanitizeForDiagnostic(rawMessage);
  const cleanCode = code || 'transport_error';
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

function normalizeDashes(text: string): string {
  return text.replace(/[\u2014\u2013]/g, '-');
}

export function formatError(err: unknown): string {
  const {code, message} = extractParts(err);

  if (code && CODE_MESSAGES[code]) {
    logTechnicalDiagnostic(code, message);
    return CODE_MESSAGES[code]!;
  }

  for (const [pattern, friendly] of TECHNICAL_PATTERNS) {
    if (pattern.test(message)) {
      logTechnicalDiagnostic(code, message);
      return friendly;
    }
  }

  if (code === 'disconnected') {
    logTechnicalDiagnostic(code, message);
    return 'Нет связи с сервером - проверь подключение';
  }

  if (/^[a-z0-9_]+$/i.test(message) && message.includes('_')) {
    logTechnicalDiagnostic(code || message, message);
    return 'Не удалось выполнить действие - попробуй ещё раз';
  }

  return normalizeDashes(message) || 'Не удалось выполнить действие';
}

export function formatDegradedReason(reason: string | null | undefined): string | null {
  const trimmed = (reason ?? '').trim();
  if (!trimmed) {
    return null;
  }
  if (CODE_MESSAGES[trimmed]) {
    logTechnicalDiagnostic(trimmed, trimmed, 'source');
    return CODE_MESSAGES[trimmed]!;
  }
  for (const [pattern, friendly] of TECHNICAL_PATTERNS) {
    if (pattern.test(trimmed)) {
      logTechnicalDiagnostic('degraded_reason', trimmed, 'source');
      return friendly;
    }
  }
  if (/^[a-z0-9_]+$/i.test(trimmed) && trimmed.includes('_')) {
    logTechnicalDiagnostic('degraded_reason', trimmed, 'source');
    return 'Источник временно недоступен - проверь настройки подключения';
  }
  return normalizeDashes(trimmed);
}
