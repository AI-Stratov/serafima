import type {TelegramChat, TelegramSaveInput, TelegramSourceStatus, TrayFeedResponse} from './types';

export type TelegramSessionBackend = 'sqlite' | 'redisthon' | 'alchemysession';

export interface SentrySourceStatus {
  available: boolean;
  managed: boolean;
  configured: boolean;
  token_configured: boolean;
  base_url: string | null;
  ca_file: string | null;
  organization: string;
  projects: string[];
  poll_interval_seconds: number;
  write_enabled: boolean;
  token_revision: string;
  settings_revision: string;
  error: string | null;
}

export interface SentrySaveInput {
  base_url: string;
  organization: string;
  projects: string[];
  poll_interval_seconds: number;
  write_enabled: boolean;
  ca_file: string | null;
  token: string | null;
}

export interface SentryTransportSaveInput extends SentrySaveInput {
  settings_revision: string;
  token_revision: string;
}

export interface SentryCheckResult {
  ok: boolean;
  account?: string;
  base_url?: string;
  version?: string;
  scopes?: string[];
  scopes_known?: boolean;
  has_event_read?: boolean | null;
  has_event_write?: boolean | null;
  scopes_message?: string;
  write_enabled?: boolean;
  write_ready?: boolean | null;
}

export interface MailCalendarSourceStatus {
  available: boolean;
  managed: boolean;
  configured: boolean;
  caldav_configured: boolean;
  imap_configured: boolean;
  token_configured: boolean;
  caldav_password_configured?: boolean;
  imap_password_configured?: boolean;
  caldav_enabled: boolean;
  caldav_url: string | null;
  caldav_username: string | null;
  imap_enabled: boolean;
  imap_host: string | null;
  imap_port: number;
  imap_use_ssl: boolean;
  imap_username: string | null;
  imap_folder: string;
  important_senders: string[];
  meeting_lead_minutes: number;
  poll_interval_seconds: number;
  ca_file: string | null;
  token_revision: string;
  settings_revision: string;
  error: string | null;
}

export interface MailCalendarSaveInput {
  caldav_enabled: boolean;
  caldav_url: string | null;
  caldav_username: string | null;
  imap_enabled: boolean;
  imap_host: string | null;
  imap_port: number;
  imap_use_ssl: boolean;
  imap_username: string | null;
  imap_folder: string;
  important_senders: string[];
  meeting_lead_minutes: number;
  poll_interval_seconds: number;
  ca_file: string | null;
  secret: string | null;
}

export interface MailCalendarTransportSaveInput extends MailCalendarSaveInput {
  settings_revision: string;
  token_revision: string;
}

export interface MailCalendarChannelCheck {
  enabled?: boolean;
  ok?: boolean;
  status?: string;
  error_code?: string;
  error?: string;
}

export interface MailCalendarCheckResult {
  ok: boolean;
  caldav?: MailCalendarChannelCheck;
  imap?: MailCalendarChannelCheck;
}

export interface TelegramFullSourceStatus extends TelegramSourceStatus {
  available?: boolean;
  read_only?: boolean;
  token_configured?: boolean;
  api_hash_configured?: boolean;
  session_configured?: boolean;
  api_id?: number | null;
  session_backend?: TelegramSessionBackend;
  session_name?: string;
  backend_dsn_configured?: boolean;
  poll_interval_seconds?: number;
  mention_handles?: string[];
  token_revision?: string;
  session_warning?: string;
}

export interface TelegramFullSaveInput {
  api_id: number | null;
  session_backend: TelegramSessionBackend;
  session_name: string;
  backend_dsn?: string | null;
  poll_interval_seconds: number;
  mention_handles: string[];
  allowed_chats: TelegramChat[];
  session_secret: string | null;
}

export interface TelegramTransportSaveInput extends TelegramFullSaveInput {
  settings_revision: string;
  token_revision: string;
}

export interface TelegramCheckResult {
  ok: boolean;
  read_only?: boolean;
  session_backend?: string;
  session_name?: string;
  allowed_chat_count?: number;
  account?: {
    id?: number | null;
    username?: string | null;
    first_name?: string | null;
  };
}

export interface WorkSourcePollResponse {
  poll: Record<string, unknown>;
  feed?: TrayFeedResponse;
}

export interface WorkSourcesTransportSlice {
  saveSentry?: (input: SentryTransportSaveInput) => Promise<SentrySourceStatus>;
  removeSentryToken?: (token_revision: string) => Promise<SentrySourceStatus>;
  checkSentry?: () => Promise<SentryCheckResult>;
  pollSentryNow?: () => Promise<WorkSourcePollResponse>;
  saveMailCalendar?: (
    input: MailCalendarTransportSaveInput,
  ) => Promise<MailCalendarSourceStatus>;
  removeMailCalendarSecret?: (
    token_revision: string,
  ) => Promise<MailCalendarSourceStatus>;
  checkMailCalendar?: () => Promise<MailCalendarCheckResult>;
  pollMailCalendarNow?: () => Promise<WorkSourcePollResponse>;
  saveTelegramFull?: (
    input: TelegramTransportSaveInput,
  ) => Promise<TelegramFullSourceStatus>;
  removeTelegramSession?: (
    token_revision: string,
  ) => Promise<TelegramFullSourceStatus>;
  checkTelegram?: () => Promise<TelegramCheckResult>;
  pollTelegramNow?: () => Promise<WorkSourcePollResponse>;
}

export interface WorkSourcesActions {
  saveSentry: (input: SentrySaveInput) => Promise<SentrySourceStatus>;
  removeSentryToken: () => Promise<SentrySourceStatus>;
  checkSentry: () => Promise<SentryCheckResult>;
  pollSentryNow: () => Promise<Record<string, unknown>>;
  saveMailCalendar: (input: MailCalendarSaveInput) => Promise<MailCalendarSourceStatus>;
  removeMailCalendarSecret: () => Promise<MailCalendarSourceStatus>;
  checkMailCalendar: () => Promise<MailCalendarCheckResult>;
  pollMailCalendarNow: () => Promise<Record<string, unknown>>;
  saveTelegram: (input: TelegramSaveInput) => Promise<TelegramSourceStatus>;
  saveTelegramFull: (input: TelegramFullSaveInput) => Promise<TelegramFullSourceStatus>;
  removeTelegramSession: () => Promise<TelegramFullSourceStatus>;
  checkTelegram: () => Promise<TelegramCheckResult>;
  pollTelegramNow: () => Promise<Record<string, unknown>>;
}
