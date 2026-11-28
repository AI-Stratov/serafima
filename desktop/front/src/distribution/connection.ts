export interface ConnectionStatus {
  readonly state: 'ready' | 'setup_required' | 'blocked';
  readonly issue: string | null;
}

interface NativeApi {
  readonly __TAURI__?: {readonly core: {readonly invoke: (command: string, input?: Record<string, unknown>) => Promise<unknown>}};
}

export class ConnectionError extends Error {
  constructor(readonly code: string) {
    super('Connection operation failed');
  }
}

const messages: Record<string, string> = {
  bad_request: 'Проверьте данные сервера и ключ доступа.',
  invalid_descriptor: 'Данные сервера не подходят. Запросите новые данные подключения.',
  connection_failed: 'Не удалось подключиться. Проверьте данные сервера, ключ доступа и доступ к сети.',
  unsupported_server: 'Сервер не поддерживает эту версию приложения. Обратитесь к администратору.',
  setup_busy: 'Подключение уже проверяется. Дождитесь завершения и проверьте сохранение.',
  already_configured: 'Подключение уже сохранено. Откройте чат после перезапуска.',
  storage_unavailable: 'Не удалось сохранить подключение. Создайте отчёт диагностики.',
  outcome_unknown: 'Не удалось подтвердить сохранение. Проверьте сохранение перед новой попыткой.',
  restart_unavailable: 'Не удалось перезапустить приложение. Закройте и откройте Серафиму.',
  config_invalid: 'Данные подключения повреждены или относятся к другому продукту. Создайте отчёт диагностики.',
  config_unavailable: 'Не удалось прочитать подключение. Создайте отчёт диагностики.',
  state_invalid: 'Не удалось открыть сохранённые данные. Создайте отчёт диагностики.',
  state_busy: 'Серафима уже открыта. Закройте другое окно приложения и откройте Серафиму снова.',
  setup_unavailable: 'Настройка подключения недоступна. Создайте отчёт диагностики.',
};

export function connectionMessage(reason: unknown): string {
  const code = typeof reason === 'string' ? reason : typeof reason === 'object' && reason !== null && 'code' in reason ? reason.code : null;
  return typeof code === 'string' && Object.hasOwn(messages, code) ? messages[code]! : 'Не удалось выполнить действие. Создайте отчёт диагностики и попробуйте позже.';
}

async function invoke(command: string, input?: Record<string, unknown>): Promise<unknown> {
  const api = (window as unknown as NativeApi).__TAURI__;
  if (!api) throw new ConnectionError('setup_unavailable');
  try { return await api.core.invoke(command, input); }
  catch (reason) {
    const code = typeof reason === 'object' && reason !== null && 'code' in reason && typeof reason.code === 'string' ? reason.code : 'operation_failed';
    throw new ConnectionError(code);
  }
}

export async function connectionStatus(): Promise<ConnectionStatus> {
  const value = await invoke('ui_connection_status');
  if (typeof value !== 'object' || value === null || !('state' in value) || typeof value.state !== 'string' || !['ready', 'setup_required', 'blocked'].includes(value.state) || !('issue' in value) || !(value.issue === null || typeof value.issue === 'string')) throw new ConnectionError('operation_failed');
  return {state: value.state as ConnectionStatus['state'], issue: value.issue};
}

export async function setupConnection(descriptor: string, token: string): Promise<void> {
  const value = await invoke('ui_connection_setup', {descriptor, token});
  if (typeof value !== 'object' || value === null || !('status' in value) || value.status !== 'saved' || !('restart_required' in value) || value.restart_required !== true) throw new ConnectionError('outcome_unknown');
}

export async function restartConnection(): Promise<void> {
  await invoke('ui_connection_restart');
}

export async function supportReport(): Promise<string> {
  const value = await invoke('ui_support_report');
  if (typeof value !== 'object' || value === null || !('schema' in value) || value.schema !== 'serafima.support-report/1') throw new ConnectionError('operation_failed');
  const text = JSON.stringify(value, null, 2);
  if (new TextEncoder().encode(text).length > 131072) throw new ConnectionError('operation_failed');
  return text;
}
