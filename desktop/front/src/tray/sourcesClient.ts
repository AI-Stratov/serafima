import type {TrayStoreState} from './state';
import type {
  ConfluenceSourceStatus,
  GitLabSourceStatus,
  GitLabWatchInput,
  JiraSourceStatus,
  SourcesStatus,
  TelegramSaveInput,
  TelegramSourceStatus,
  TrayFeedResponse,
  TrayTransport,
  VoiceSourceStatus,
} from './types';

export interface SourcesHost {
  readonly transport: TrayTransport;
  readonly state: TrayStoreState;
  loadSources(): Promise<void>;
  applyFeed(feed: TrayFeedResponse): Promise<void>;
  applySources(patch: Partial<SourcesStatus>): Promise<void>;
}

async function updateSourceSlice<K extends keyof SourcesStatus, T extends NonNullable<SourcesStatus[K]>>(
  host: SourcesHost,
  key: K,
  action: () => Promise<T>,
): Promise<T> {
  let next: T;
  try {
    next = await action();
  } catch (err) {
    await host.loadSources();
    throw err;
  }
  await host.applySources({[key]: next});
  return next;
}

export async function saveTelegramSource(host: SourcesHost, input: TelegramSaveInput): Promise<TelegramSourceStatus> {
  const save = host.transport.saveTelegram;
  if (!save) {
    throw new Error('Настройки Telegram недоступны');
  }
  return await updateSourceSlice(host, 'telegram', () => save(input));
}

export async function saveGitLabSource(
  host: SourcesHost,
  input: {base_url: string; token: string},
): Promise<GitLabSourceStatus> {
  const expected_revision = host.state.sources?.gitlab?.resource_revision ?? 'g1';
  return await updateSourceSlice(host, 'gitlab', () =>
    host.transport.saveGitLab({
      base_url: input.base_url,
      token: input.token,
      expected_revision,
    }),
  );
}

export async function removeGitLabSource(host: SourcesHost): Promise<GitLabSourceStatus> {
  const expected_revision = host.state.sources?.gitlab?.resource_revision ?? 'g1';
  return await updateSourceSlice(host, 'gitlab', () =>
    host.transport.removeGitLab(expected_revision),
  );
}

export function gitLabWatchActions(sources: () => SourcesHost) {
  return {
    async configure(input: GitLabWatchInput): Promise<GitLabSourceStatus> {
      const host = sources();
      const expected_revision = host.state.sources?.gitlab?.watch?.resource_revision ?? 'gw1';
      return await updateSourceSlice(host, 'gitlab', () =>
        host.transport.configureGitLabWatch({...input, expected_revision}),
      );
    },
    async confirm(inboxId: string): Promise<void> {
      const host = sources();
      const revision = host.state.sources?.gitlab?.watch.resource_revision;
      if (!revision) throw new Error('Обнови подключение GitLab');
      await host.transport.confirmGitLabReview(inboxId, revision);
      await host.loadSources();
    },
  };
}

export async function saveJiraSource(
  host: SourcesHost,
  input: {
    base_url: string;
    poll_jql: string;
    poll_interval_seconds: number;
    ca_file: string | null;
    token: string | null;
  },
): Promise<JiraSourceStatus> {
  const current = host.state.sources?.jira;
  return await updateSourceSlice(host, 'jira', () =>
    host.transport.saveJira({
      base_url: input.base_url,
      poll_jql: input.poll_jql,
      poll_interval_seconds: input.poll_interval_seconds,
      ca_file: input.ca_file,
      settings_revision: current?.settings_revision ?? 's1',
      token: input.token,
      token_revision: current?.token_revision ?? 'j1',
    }),
  );
}

export async function removeJiraTokenSource(host: SourcesHost): Promise<JiraSourceStatus> {
  const token_revision = host.state.sources?.jira?.token_revision ?? 'j1';
  return await updateSourceSlice(host, 'jira', () => host.transport.removeJiraToken(token_revision));
}

export async function pollJiraNowSource(host: SourcesHost): Promise<Record<string, unknown>> {
  const out = await host.transport.pollJiraNow();
  await host.applyFeed(out.feed);
  return out.poll;
}

export async function saveConfluenceSource(
  host: SourcesHost,
  input: {
    base_url: string;
    default_space: string | null;
    ca_file: string | null;
    token: string | null;
  },
): Promise<ConfluenceSourceStatus> {
  const saveFn = host.transport.saveConfluence;
  if (!saveFn) {
    throw new Error('Настройка Confluence недоступна');
  }
  const current = host.state.sources?.confluence;
  return await updateSourceSlice(host, 'confluence', () =>
    saveFn({
      base_url: input.base_url,
      default_space: input.default_space,
      ca_file: input.ca_file,
      settings_revision: current?.settings_revision ?? 's1',
      token: input.token,
      token_revision: current?.token_revision ?? 'c1',
    }),
  );
}

export async function removeConfluenceTokenSource(
  host: SourcesHost,
): Promise<ConfluenceSourceStatus> {
  const removeFn = host.transport.removeConfluenceToken;
  if (!removeFn) {
    throw new Error('Настройка Confluence недоступна');
  }
  const token_revision = host.state.sources?.confluence?.token_revision ?? 'c1';
  return await updateSourceSlice(host, 'confluence', () => removeFn(token_revision));
}

export async function saveVoiceSource(
  host: SourcesHost,
  input: {
    stt_url: string;
    stt_model: string | null;
    stt_language: string | null;
    tts_url: string | null;
    tts_model: string | null;
    tts_voice: string | null;
    ws_enabled: boolean;
    port: number;
    persona_name: string | null;
    stt_token: string | null;
  },
): Promise<VoiceSourceStatus> {
  const saveFn = host.transport.saveVoice;
  if (!saveFn) {
    throw new Error('Настройка голоса недоступна');
  }
  const current = host.state.sources?.voice;
  return await updateSourceSlice(host, 'voice', () =>
    saveFn({
      stt_url: input.stt_url,
      stt_model: input.stt_model,
      stt_language: input.stt_language,
      tts_url: input.tts_url,
      tts_model: input.tts_model,
      tts_voice: input.tts_voice,
      ws_enabled: input.ws_enabled,
      port: input.port,
      persona_name: input.persona_name,
      settings_revision: current?.settings_revision ?? 's1',
      stt_token: input.stt_token,
      token_revision: current?.token_revision ?? 'v1',
    }),
  );
}

export async function removeVoiceTokenSource(host: SourcesHost): Promise<VoiceSourceStatus> {
  const removeFn = host.transport.removeVoiceToken;
  if (!removeFn) {
    throw new Error('Настройка голоса недоступна');
  }
  const token_revision = host.state.sources?.voice?.token_revision ?? 'v1';
  return await updateSourceSlice(host, 'voice', () => removeFn(token_revision));
}
