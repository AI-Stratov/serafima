export const NOW = new Date('2026-10-27T12:00:00+03:00');
export const busy = {
  type: 'cabinet',
  problems: [],
  cases: [
    {
      id: 11, goal: 'Ночные сборки sample-web', status: 'done', holder: 'sima', state: 'сделано', awaiting: true,
      done_when: 'ночные сборки снова зелёные три ночи подряд', check_at: 'завтра 09:00', plan: '', facts: [], steps: [], foreign: false, children: [],
    },
    {
      id: 12, goal: 'Отчёт по релизу 2.15', status: 'working', holder: 'sima', state: 'в работе',
      done_when: 'отчёт в Confluence и ссылка в чате релиза', check_at: 'сегодня 16:00', deadline: 'пятница', plan: 'собрать изменения из Jira, сверить с MR',
      facts: ['в релизе 14 задач', 'два MR ещё не влиты'],
      steps: [{at: '10:12', progress: true, note: 'собрала изменения из Jira'}, {at: '11:40', progress: false, note: 'жду ответа от Ольги по MR'}],
      foreign: false,
      children: [{
        id: 31, goal: 'сверить MR с задачами', kind: 'разведка', assignee: 'GLM', status: 'review', state: 'на приёмке', holder: 'executor',
        key: 'release-215-mr', lease: 'runner-mac', verdict: 'отчёт полный, сверено с GitLab', undecided: true, acceptable: true, tests: null,
        done_when: '', check_at: '', plan: '', facts: [], steps: [], foreign: false, children: [],
        artifacts: [{what: 'отчёт', url: 'https://example.test/report'}],
      }],
    },
    {
      id: 13, goal: 'Ревью от Ольги', status: 'working', holder: 'executor', assignee: 'Ольга', state: 'в работе',
      done_when: 'замечания разобраны', check_at: 'завтра 12:00', plan: '', facts: [], steps: [], foreign: true, children: [],
    },
    {
      id: 14, goal: 'Найти окно для встречи с командой', status: 'accepted', holder: 'sima', state: 'принято', closed: true, accepted: 'вчера',
      done_when: 'встреча в календаре', check_at: '', plan: '', facts: [], steps: [], foreign: false, children: [],
    },
  ],
  reminders: [{id: 5, at: 'завтра 10:00', note: 'спросить Ольгу про отпуск'}],
  pause: null,
  acceptance: {
    week: {closed: 4, accepted: 3, median_minutes: 95},
    month: {closed: 15, accepted: 12, median_minutes: 210},
    goals_week: {reads: 2, acceptor: 1, owner: 1},
    goals_month: {reads: 7, acceptor: 4, owner: 3},
    rows: [
      {slug: 'release-215-mr', title: 'сверить MR с задачами', checks: 2, text: 'Сверила 14 задач с MR: два не влиты, остальное совпадает.', accepted: null, reason: '', verdict: 'принять'},
      {slug: 'flaky-auth', title: 'найти, почему падает auth_refresh', checks: 1, text: 'Таймаут в тесте, поправлен.', accepted: true, reason: '', verdict: 'принять', ready: '2026-10-26T15:10:00+03:00', decided: '2026-10-26T16:40:00+03:00'},
    ],
  },
  runners: [{host: 'mac-studio', online: true, seen: '', works: 1, executors: [{name: 'GLM', kinds: ['разведка', 'прототип'], parallel: 2}]}],
};

export const empty = {
  type: 'cabinet',
  problems: [],
  cases: [],
  reminders: [],
  pause: null,
  acceptance: {week: {closed: 0, accepted: 0}, month: {closed: 0, accepted: 0}, rows: []},
  runners: [],
};

export const sections = {
  ...busy,
  cases: [...busy.cases, {
    ...busy.cases[1], id: 77, goal: 'Разведчик: [Sentry] новая ошибка SIGNAL-STATS-30 [error unresolved] ClickHouseError: ClickHouse вернул Code: 999. DB::Exception: Received from clickhouse-shard-02.internal:9000. DB::Exception: Timeout_exceeded_while_reading_from_socket_after_300000_ms',
    children: [{...busy.cases[1].children[0], id: 78, goal: 'Разведчик: [Sentry] новая ошибка SIGNAL-STATS-30 [error unresolved] ClickHouseError: ClickHouse вернул Code: 999. DB::Exception: Received from clickhouse-shard-02.internal:9000. DB::Exception: Timeout_exceeded_while_reading_from_socket_after_300000_ms'}],
  }],
  schedule: {
    lines: [
      {label: 'Работа', value: 'пн-пт 09:00-18:00', note: ''},
      {label: 'Сон', value: '23:00-08:00', note: 'по умолчанию'},
      {label: 'Тишина', value: 'до 15:00', note: 'разовая, не сон'},
    ],
    work: '09:00-18:00',
    sleep: '',
  },
  day: {urgent: 1, asked: 2, digest: 5, silent: 3, rows: [
    {at: '2026-10-27T11:20:00+03:00', source: 'почта', what: 'Рассылка о вебинаре по Kubernetes', reason: 'не про твою работу', text: 'В сводку не положила: таких писем было три за неделю.'},
  ]},
  platform: {limit: 4, busy: 1, queued: 0, refusals: 2, waits: 1, asks: 3, asks_per_day: 8},
  limits: [
    {key: 'interruptions', title: 'Обращений в день', value: 8, ceiling: 12, owner: false, last: 'Подняла с 6 до 8 в понедельник: ты отвечал на всё.'},
    {key: 'parallel', title: 'Работ разом', value: 2, ceiling: 4, owner: true},
  ],
  trust: [
    {key: 'jira_transition@work', title: 'Переводить задачи в Jira', level: 'notify'},
    {key: 'mail_send@personal', title: 'Отправлять письма от твоего имени', level: 'ask', irreversible: true},
  ],
  rules: ['Не писать после 21:00, кроме прода', 'Про прод писать всегда, даже ночью'],
  critical: ['падение прода sample-web'],
  refused: [{id: 77, at: 'сегодня 10:40', title: 'Открыть MR с правкой таймаута', details: 'ветка fix/auth-timeout, 2 файла'}],
  profile: 'Зовут Андрей. Команда платформы, отвечает за sample-web и ночные сборки.\nПишет коротко, утром не любит созвоны.',
  journal: [
    {at: '2026-10-25T21:30:00+03:00', origin: 'Копия по расписанию', key: 'backup', what: 'копия данных', effect: '', args: '', ok: true, result: '18,4 МБ', role: '', kind: 'action', word: 'действие', doing: 'делаю копию данных', outcome: 'готово, 18,4 МБ', detail: '', occasion: 'сама, по расписанию'},
    {at: '2026-10-26T17:20:00+03:00', origin: 'по кнопке владельца', key: 'calendar_move', what: 'перенести встречу', effect: '', args: 'id: 4411, to: 2026-10-29T11:00', ok: true, result: 'перенесено', role: '', kind: 'action', word: 'действие', doing: 'переношу встречу с командой на среду, 11:00', outcome: 'перенесла', detail: 'встреча: «Планирование», было: пн 15:00', occasion: 'по твоей кнопке'},
    {at: '2026-10-27T09:38:00+03:00', origin: 'дело «Открытые задачи в Jira»', key: 'jira_issue', what: 'открыть SIG-405', effect: '', args: 'key: SIG-405', ok: false, result: 'нет доступа к проекту OPS', role: '', kind: 'action', word: 'действие', doing: 'открываю SIG-405', outcome: 'не получилось', detail: '', occasion: 'дело «Открытые задачи в Jira»'},
    {at: '2026-10-27T10:13:00+03:00', origin: 'разговор', key: 'jira_search', what: 'посмотрела задачи релиза 2.15', effect: '', args: 'jql: project = SIG AND fixVersion = 2.15', ok: true, result: '14 задач', role: '', kind: 'action', word: 'действие', doing: 'ищу задачи релиза 2.15 в Jira', outcome: 'нашла 14', detail: 'запрос: project = SIG AND fixVersion = 2.15', occasion: 'по твоей просьбе'},
    {at: '2026-10-27T10:42:00+03:00', origin: 'по кнопке владельца', key: 'skill_edit', what: 'поправить навык', effect: '', args: '--- name: morning-brief\ntimezone: Europe/Moscow', ok: true, result: 'сохранено', role: '', kind: 'action', word: 'действие', doing: 'правлю навык «Утренний бриф»: черновик к 9:00', outcome: 'готово', detail: '', occasion: 'по твоей кнопке'},
  ],
  protocols: [
    {kind: 'tunable', name: 'Сводка', on: 'в начале, середине и конце рабочего дня', give: 'Сима', deliver: 'строки, о которых не писала сразу', knob: 'digest', value: '09:30, 13:00, 17:30', last: '2026-10-27T13:00:00+03:00', next: '2026-10-27T17:30:00+03:00'},
    {kind: 'tunable', name: 'Сводка за неделю', on: 'по пятницам', give: 'Сима', deliver: 'что сделано за неделю', knob: 'weekly', value: 'пт'},
    {kind: 'tunable', name: 'Утро робота', on: 'при первом появлении утром', give: 'Робот', deliver: 'приветствие и план дня', knob: 'morning', value: ''},
    {kind: 'builtin', name: 'Проверка дел', on: 'по времени проверки дела', give: 'Сима', deliver: 'смотрит, сдвинулось ли дело'},
  ],
  skills: [{id: 'brief', name: 'Бриф', description: 'утренний обзор почты, календаря и сборок', schedule: 'в 09:30', text: 'Посмотри почту, календарь и ночные сборки.\nПиши коротко.'}],
  roles: [{id: 'ci', name: 'Дежурный по сборкам', description: 'Смотрит упавшие ночные сборки и ищет коммит, после которого они упали.', triggers: ['сборка упала'], status: 'active', word: 'активна', place: 'sample-web', counts: '7 отчётов, 6 принято', last: 'вчера 03:10', text: 'Найди коммит, после которого упали тесты.'}],
  connectors: [
    {id: 'jira', kind: 'jira', name: 'Jira', write: true, prod: false, watch: true, secret: true},
    {id: 'grafana', kind: 'grafana', name: 'Grafana', write: false, prod: true, watch: false, secret: true, error: 'Grafana не отвечает с 09:12, попробую снова через 10 минут.'},
  ],
  body: {
    link: 'Робот на связи', voice: 'голос kseniya · громкость 60%',
    rules: ['Говорит только днём, с 10 до 19', 'Молчит, пока ты на созвоне'],
    source: 'Реплики на утро',
    cues: [{title: 'Утро', lines: ['Доброе утро! Сборки ночью зелёные.', 'Сегодня три встречи, первая в 11.']}],
  },
  metrics: {days: 7, sections: [{title: 'Обращения', lines: [
    {label: 'срочные', day: '1', week: '6', before: '9'},
    {label: 'вопросы с кнопкой', day: '2', week: '11', before: '14'},
  ], notes: ['Ответила на 9 из 11 вопросов в первые 10 минут.']}]},
  backup: {
    place: '/srv/serafima/backup', running: false, last: {at: 'сегодня 04:00', bytes: 3_250_000}, next: 'завтра 04:00',
    check: {at: 'воскресенье 05:00', ok: true, what: 'копия открылась, данные читаются', name: 'serafima-2026-10-26.age'},
    parts: [{path: 'state.db', why: 'дела, память, журнал'}], left_out: [{path: 'cache/', why: 'собирается заново'}],
  },
  prompts: {version: '2026.10.25', packages: [{name: 'team-work', version: '1.4.0'}]},
};
