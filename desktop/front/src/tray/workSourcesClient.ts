import type {SourcesHost} from './sourcesClient';
import type {SourcesStatus} from './types';
import type {
  MailCalendarCheckResult,
  MailCalendarSaveInput,
  MailCalendarSourceStatus,
  SentryCheckResult,
  SentrySaveInput,
  SentrySourceStatus,
  TelegramCheckResult,
  TelegramFullSaveInput,
  TelegramFullSourceStatus,
  WorkSourcesActions,
} from './workSourcesTypes';

async function mutateSlice<
  K extends keyof SourcesStatus,
  T extends NonNullable<SourcesStatus[K]>,
>(host: SourcesHost, key: K, action: () => Promise<T>): Promise<T> {
  let next: T;
  try {
    next = await action();
  } catch (err) {
    await host.loadSources();
    throw err;
  }
  await host.applySources({[key]: next} as Partial<SourcesStatus>);
  return next;
}

export function formatSentryCheckMessage(res: SentryCheckResult): string {
  const parts: string[] = [];
  const who = res.account ? ` (${res.account})` : '';
  parts.push(`Связь с Sentry есть${who}`);
  if (res.scopes_known === true) {
    const scopeList = res.scopes && res.scopes.length > 0 ? res.scopes.join(', ') : 'пусто';
    const writeFlag = res.has_event_write ? 'event:write есть' : 'event:write нет';
    parts.push(`scopes: ${scopeList} (${writeFlag})`);
  } else if (res.scopes_known === false) {
    parts.push('auth.scopes не передан сервером - права токена не установлены');
  }
  if (res.write_enabled === false) {
    parts.push('локальная запись выключена (write_enabled=false)');
  } else if (res.write_ready === true) {
    parts.push('запись готова');
  } else if (res.write_ready === false) {
    parts.push('запись недоступна по правам токена');
  }
  return parts.join('. ');
}

export function formatMailCalendarCheckMessage(res: MailCalendarCheckResult): string {
  const describe = (label: string, ch?: {enabled?: boolean; ok?: boolean; error?: string}) => {
    if (!ch || ch.enabled === false) {
      return `${label}: выключен`;
    }
    if (ch.ok) {
      return `${label}: связь есть`;
    }
    return `${label}: ошибка${ch.error ? ` (${ch.error})` : ''}`;
  };
  return `${describe('CalDAV', res.caldav)}; ${describe('IMAP', res.imap)}`;
}

export function formatTelegramCheckMessage(res: TelegramCheckResult): string {
  const user = res.account?.username || res.account?.first_name || '';
  const who = user ? ` (${user})` : '';
  const count =
    typeof res.allowed_chat_count === 'number'
      ? `, чатов в allowlist: ${res.allowed_chat_count}`
      : '';
  return `Связь с Telegram есть${who}${count}`;
}

export async function saveSentrySource(
  host: SourcesHost,
  input: SentrySaveInput,
): Promise<SentrySourceStatus> {
  const saveFn = host.transport.saveSentry;
  if (!saveFn) {
    throw new Error('Настройка Sentry недоступна');
  }
  const current = host.state.sources?.sentry;
  return await mutateSlice(host, 'sentry', () =>
    saveFn({
      ...input,
      settings_revision: current?.settings_revision ?? 's1',
      token_revision: current?.token_revision ?? 'n1',
    }),
  );
}

export async function removeSentryTokenSource(
  host: SourcesHost,
): Promise<SentrySourceStatus> {
  const removeFn = host.transport.removeSentryToken;
  if (!removeFn) {
    throw new Error('Настройка Sentry недоступна');
  }
  const token_revision = host.state.sources?.sentry?.token_revision ?? 'n1';
  return await mutateSlice(host, 'sentry', () => removeFn(token_revision));
}

export async function checkSentrySource(host: SourcesHost): Promise<SentryCheckResult> {
  const checkFn = host.transport.checkSentry;
  if (!checkFn) {
    throw new Error('Проверка Sentry недоступна');
  }
  return await checkFn();
}

export async function pollSentryNowSource(
  host: SourcesHost,
): Promise<Record<string, unknown>> {
  const pollFn = host.transport.pollSentryNow;
  if (!pollFn) {
    throw new Error('Опрос Sentry недоступен');
  }
  const out = await pollFn();
  if (out.feed) {
    await host.applyFeed(out.feed);
  }
  return out.poll;
}

export async function saveMailCalendarSource(
  host: SourcesHost,
  input: MailCalendarSaveInput,
): Promise<MailCalendarSourceStatus> {
  const saveFn = host.transport.saveMailCalendar;
  if (!saveFn) {
    throw new Error('Настройка почты и календаря недоступна');
  }
  const current = host.state.sources?.mail_calendar;
  return await mutateSlice(host, 'mail_calendar', () =>
    saveFn({
      ...input,
      settings_revision: current?.settings_revision ?? 's1',
      token_revision: current?.token_revision ?? 'm1',
    }),
  );
}

export async function removeMailCalendarSecretSource(
  host: SourcesHost,
): Promise<MailCalendarSourceStatus> {
  const removeFn = host.transport.removeMailCalendarSecret;
  if (!removeFn) {
    throw new Error('Настройка почты и календаря недоступна');
  }
  const token_revision = host.state.sources?.mail_calendar?.token_revision ?? 'm1';
  return await mutateSlice(host, 'mail_calendar', () => removeFn(token_revision));
}

export async function checkMailCalendarSource(
  host: SourcesHost,
): Promise<MailCalendarCheckResult> {
  const checkFn = host.transport.checkMailCalendar;
  if (!checkFn) {
    throw new Error('Проверка почты и календаря недоступна');
  }
  return await checkFn();
}

export async function pollMailCalendarNowSource(
  host: SourcesHost,
): Promise<Record<string, unknown>> {
  const pollFn = host.transport.pollMailCalendarNow;
  if (!pollFn) {
    throw new Error('Опрос почты и календаря недоступен');
  }
  const out = await pollFn();
  if (out.feed) {
    await host.applyFeed(out.feed);
  }
  return out.poll;
}

export async function saveTelegramFullSource(
  host: SourcesHost,
  input: TelegramFullSaveInput,
): Promise<TelegramFullSourceStatus> {
  const saveFn = host.transport.saveTelegramFull;
  if (!saveFn) {
    throw new Error('Настройка Telegram недоступна');
  }
  const raw = host.state.sources?.telegram;
  const current = raw && !('error' in raw) ? raw : undefined;
  return await mutateSlice(host, 'telegram', () =>
    saveFn({
      ...input,
      settings_revision: current?.settings_revision ?? 's1',
      token_revision: current?.token_revision ?? 't1',
    }),
  );
}

export async function removeTelegramSessionSource(
  host: SourcesHost,
): Promise<TelegramFullSourceStatus> {
  const removeFn = host.transport.removeTelegramSession;
  if (!removeFn) {
    throw new Error('Настройка Telegram недоступна');
  }
  const raw = host.state.sources?.telegram;
  const current = raw && !('error' in raw) ? raw : undefined;
  const token_revision = current?.token_revision ?? 't1';
  return await mutateSlice(host, 'telegram', () => removeFn(token_revision));
}

export async function checkTelegramSource(
  host: SourcesHost,
): Promise<TelegramCheckResult> {
  const checkFn = host.transport.checkTelegram;
  if (!checkFn) {
    throw new Error('Проверка Telegram недоступна');
  }
  return await checkFn();
}

export async function pollTelegramNowSource(
  host: SourcesHost,
): Promise<Record<string, unknown>> {
  const pollFn = host.transport.pollTelegramNow;
  if (!pollFn) {
    throw new Error('Опрос Telegram недоступен');
  }
  const out = await pollFn();
  if (out.feed) {
    await host.applyFeed(out.feed);
  }
  return out.poll;
}

export function createWorkSourcesActions(
  getHost: () => SourcesHost,
): WorkSourcesActions {
  return {
    saveSentry: input => saveSentrySource(getHost(), input),
    removeSentryToken: () => removeSentryTokenSource(getHost()),
    checkSentry: () => checkSentrySource(getHost()),
    pollSentryNow: () => pollSentryNowSource(getHost()),
    saveMailCalendar: input => saveMailCalendarSource(getHost(), input),
    removeMailCalendarSecret: () => removeMailCalendarSecretSource(getHost()),
    checkMailCalendar: () => checkMailCalendarSource(getHost()),
    pollMailCalendarNow: () => pollMailCalendarNowSource(getHost()),
    saveTelegram: async input => {
      const host = getHost();
      const save = host.transport.saveTelegram;
      if (!save) {
        throw new Error('Настройки Telegram недоступны');
      }
      return await mutateSlice(host, 'telegram', () => save(input));
    },
    saveTelegramFull: input => saveTelegramFullSource(getHost(), input),
    removeTelegramSession: () => removeTelegramSessionSource(getHost()),
    checkTelegram: () => checkTelegramSource(getHost()),
    pollTelegramNow: () => pollTelegramNowSource(getHost()),
  };
}
