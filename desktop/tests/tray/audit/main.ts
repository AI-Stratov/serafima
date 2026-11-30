import type {
  ActionGateResponse,
  SettingsTab,
  SuggestionCard,
  ThemePreference,
  TrayRuntimeState,
} from '../../../front/src/tray/types';

const params = new URLSearchParams(window.location.search);
const surface = params.get('surface') || 'popover';
const fixture = params.get('fixture') || 'normal';
const theme: ThemePreference = params.get('theme') === 'dark' ? 'dark' : 'light';
const tab = (params.get('tab') as SettingsTab | null) || 'sources';

const normalCards: SuggestionCard[] = [
  {
    suggestion_id: 's-jira-1',
    project_key: 'API',
    source_kind: 'jira',
    urgency: 'urgent',
    title: 'API-142: Проверка миграции таблицы событий перед релизом',
    summary: 'Новая задача · High · Марина Соколова. Необходимо проверить порядок индексов на большом объёме записей.',
    why_now: 'Без обновления > 3 дн.',
    evidence_links: [{label: 'Открыть API-142', url: 'https://jira.example.org/browse/API-142'}],
    actions: [{kind: 'open_url', label: 'Открыть API-142', url: 'https://jira.example.org/browse/API-142'}],
    created_at: '2026-11-29T10:00:00Z',
  },
  {
    suggestion_id: 's-gl-1',
    project_key: 'sample-web',
    source_kind: 'gitlab',
    urgency: 'normal',
    title: 'sample-web !755: Перевод пула соединений на тайм-аут ожидания',
    summary: 'Изменены 4 файла; два мелких замечания по закрытию соединения при отмене запроса.',
    why_now: 'Ждёт твоего ревью',
    evidence_links: [{label: 'Открыть !755', url: 'https://git.example.org/team/sample-web/-/merge_requests/755'}],
    actions: [{kind: 'open_url', label: 'Открыть !755', url: 'https://git.example.org/team/sample-web/-/merge_requests/755'}],
    created_at: '2026-11-29T11:00:00Z',
  },
  {
    suggestion_id: 's-tg-1',
    source_kind: 'telegram',
    urgency: 'normal',
    title: 'Дежурство платформы: Уточнить окно обновления ночного джоба',
    summary: 'Игорь: запускаем пересчёт после 23:00 или переносим на понедельник?',
    why_now: 'Прямой вопрос тебе',
    evidence_links: [],
    actions: [],
    created_at: '2026-11-29T11:30:00Z',
  },
];

const overflowCards: SuggestionCard[] = [
  {
    suggestion_id: 's-cal-1',
    source_kind: 'caldav',
    urgency: 'urgent',
    title: 'Архитектурная сверка контрактов памяти и интеграций с очень длинным названием темы',
    summary: 'Участники: Андрей, Марина, Олег, Елена · Подготовлен контекст по https://docs.example.org/architecture/very/long/unbreakable/segment/for/layout/audit/checking',
    why_now: new Date(Date.now() + 18 * 60_000).toISOString(),
    evidence_links: [{label: 'Открыть встречу с длинной подписью кнопки', url: 'https://cal.example.org/event/901'}],
    actions: [{kind: 'open_url', label: 'Открыть встречу', url: 'https://cal.example.org/event/901'}],
    created_at: '2026-11-29T12:00:00Z',
  },
  ...normalCards,
];

const memoryItems = [
  {
    unit_id: 'mem-1',
    unit_type: 'rule',
    body_raw: 'Проверяй наличие явного lock_timeout во всех миграциях DDL для высоконагруженных таблиц.',
    occurred_at: Date.now() - 3_600_000,
    source_system: 'company_context',
    source_uri: 'projects/sample-web/rules.md',
  },
  {
    unit_id: 'mem-2',
    unit_type: 'observation',
    body_raw: 'Подтверждён разбор https://git.example.org/team/sample-web/-/merge_requests/755/super_long_path_without_breaks_for_wrapping_verification',
    occurred_at: Date.now() - 7_200_000,
    source_system: 'gitlab',
    source_uri: 'https://git.example.org/team/sample-web/-/merge_requests/755',
  },
  {
    unit_id: 'mem-3',
    unit_type: 'correction',
    body_raw: 'Не помечать фоновые нотификации тестовых стендов как срочные карточки.',
    occurred_at: Date.now() - 10_800_000,
    source_system: 'telegram',
    source_uri: '',
  },
];

const runtimeState: TrayRuntimeState = {
  server_id: 'personal-local',
  app_version: '0.3.0-beta.3 (audit)',
  presence: 'attention',
  connected: true,
  prefs: {
    hotkey: 'Alt+Space',
    sound_enabled: false,
    autostart: false,
    theme,
    quiet_until: null,
    widget_enabled: true,
    mic_device: 'Built-in Mic',
  },
  hotkey: {
    requested: 'Alt+Space',
    active: 'Alt+Space',
    conflict: null,
  },
  autostart_enabled: false,
};

const activeCards = fixture === 'overflow' ? overflowCards : normalCards;

const draftPayload: ActionGateResponse = {
  status: 'escalated',
  policy_mode: 'auto',
  executed: false,
  draft: {
    preview_token: 'ag_audit_tok_1',
    content_hash: '0'.repeat(64),
    revision: 1,
    source_kind: 'gitlab',
    action_kind: 'mr_comment',
    project_key: 'team/sample-web',
    target: 'https://git.example.org/team/sample-web/-/merge_requests/755/very_long_url_path_to_stress_target_wrap',
    target_label: '',
    action_label: 'Комментарий в MR',
    preview_text: 'Добавьте явный lock_timeout перед ALTER TABLE, иначе миграция заблокирует чтение.',
    payload: {body: 'Добавьте явный lock_timeout перед ALTER TABLE, иначе миграция заблокирует чтение.'},
    created_at: '2026-11-29T12:10:00Z',
    expires_at: '2026-11-29T12:20:00Z',
    ttl_seconds: 600,
  },
  critic: {
    rounds: 2,
    max_rounds: 2,
    verdict: 'escalate',
    issues: ['Затрагивает миграцию основной таблицы'],
    applied_rule_ids: ['rule-1'],
  },
  escalation_reason: 'Критик просит подтвердить замечание по миграции вручную',
  receipt: null,
};

(window as unknown as {__TAURI__: unknown}).__TAURI__ = {
  core: {
    invoke: async (cmd: string) => {
      switch (cmd) {
        case 'ui_tray_state': return runtimeState;
        case 'ui_tray_feed': return {
          presence_state: 'attention',
          quiet_until: null,
          total_open: activeCards.length,
          active_tasks: fixture === 'overflow'
            ? [{task_id: 't1', source_kind: 'caldav', label: 'Сверяю контекст встречи...'}]
            : [],
          cards: activeCards,
        };
        case 'ui_tray_surface': return {revision: 1, visible: true, voice: 'idle', level: 0};
        case 'ui_tray_sources_status': return {
          gitlab: {
            available: true,
            configured: true,
            instance_url: 'https://git.example.org',
            resource_revision: 'g1',
            watch: {available: true, enabled: true, url: 'https://git.example.org/team/sample-web', resource_revision: 'w1'},
            error: null,
          },
          jira: {
            available: true,
            managed: true,
            configured: true,
            token_configured: true,
            base_url: 'https://jira.example.org',
            ca_file: null,
            poll_jql: 'assignee = currentUser()',
            poll_interval_seconds: 300,
            token_revision: 'j1',
            settings_revision: 's1',
            error: null,
          },
          telegram: {
            available: true,
            configured: true,
            authorized: true,
            chats: [{id: '-100123', title: 'Дежурство платформы', mode: 'urgent'}],
            settings_revision: 't1',
            error: null,
          },
        };
        case 'ui_tray_rules_list': return [];
        case 'ui_tray_diagnostics': return [];
        case 'ui_tray_mic_devices': return ['Built-in Mic'];
        case 'ui_tray_text_snapshot': return {connected: true, default_conversation_id: 'default'};
        case 'ui_tray_memory_available': return true;
        case 'ui_tray_memory_list': return {items: memoryItems, has_more: false, next_before_seq: null};
        case 'ui_tray_memory_get': return {found: true, unit: {...memoryItems[0], provenance: {redacted: false}}};
        case 'ui_tray_memory_status': return {status: 'ok'};
        default: return {};
      }
    },
  },
  event: {
    listen: async () => () => {},
  },
};

async function mountAudit() {
  const {createApp} = await import('vue');
  await import('virtual:serafima-tokens.css');
  await import('../../../front/src/ds/base.css');
  await import('../../../front/src/tray/tray.css');
  document.documentElement.dataset.theme = theme;

  if (surface === 'widget') {
    const WidgetView = (await import('../../../front/src/tray/WidgetView.vue')).default;
    createApp(WidgetView).mount('#app');
    return;
  }

  const {TrayController, initialTrayState} = await import('../../../front/src/tray/client');
  const {makeMockTransport} = await import('../mockTransport');
  const {transport, setCards} = makeMockTransport();
  setCards(activeCards);

  const controller = new TrayController(transport, {
    ...initialTrayState(),
    prefs: runtimeState.prefs,
    hotkey: runtimeState.hotkey,
  });

  if (surface === 'settings') {
    const SettingsWindow = (await import('../../../front/src/tray/SettingsWindow.vue')).default;
    createApp(SettingsWindow, {controller, initialTab: tab}).mount('#app');
    return;
  }

  if (fixture === 'overflow') {
    controller.state.actionDraft = {
      cardId: 's-gl-1',
      response: draftPayload,
      pending: null,
      error: null,
    };
  }
  const TrayPopover = (await import('../../../front/src/tray/TrayPopover.vue')).default;
  createApp(TrayPopover, {controller}).mount('#app');
}

void mountAudit();
