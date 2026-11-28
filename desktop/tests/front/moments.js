const at = (h, m, s = 0) => new Date(Date.UTC(2026, 9, 27, h - 3, m, s)).toISOString();

const line = (from, h, m, text, extra = {}) => ({
  at: at(h, m), who: from === 'owner' ? 'владелец' : 'Сима', from, text, kind: from === 'owner' ? 'owner' : 'reply', ...extra,
});

const deed = (h, m, s, doing, extra = {}) => ({
  at: at(h, m, s), origin: 'разговор', talk: true, key: 'k', what: doing, effect: 'чтение', read: true, ok: true, doing, ...extra,
});

const morning = [
  deed(9, 40, 0, 'посмотрела почту', {origin: 'Утро', talk: false, occasion: 'утро'}),
  deed(9, 40, 5, 'нашла 3 письма', {origin: 'Утро', talk: false, occasion: 'утро'}),
];

const ask = [
  line('owner', 10, 12, 'Разберись, почему ночью падают сборки sample-web, и почини, если там просто.'),
  line('sima', 10, 12, 'Беру. Скажу, что найду.'),
];

const work = [
  deed(10, 12, 20, 'смотрю сборки за ночь', {outcome: 'упали 3'}),
  deed(10, 13, 0, 'читаю журнал упавших тестов', {detail: 'job 48211, тест auth_refresh'}),
];

const history = (lines, deeds = []) => ({type: 'history', lines, deeds});
const working = note => ({type: 'state', mood: 'working', since: 0, note});
const idle = {type: 'state', mood: 'waiting', since: 0};

const asks = {
  type: 'asks',
  items: [
    {id: 1, kind: 'owner', text: 'Открыть MR с исправлением в sample-web?\nТесты падают после коммита 4f2a1c: токен в auth_refresh истекает в полночь. MR откроется от твоего имени.'},
    {id: 2, kind: 'owner', text: 'Навык «Утренний бриф»: что изменится\nБыло: в 09:00\nСтало: в 09:30\nРазрешить?', whole: 'name: Утренний бриф\nwhen: по рабочим дням в 09:30\n\nСобери почту и календарь.'},
    {id: 3, kind: 'owner', text: 'Удалить 37 писем из рассылок?'},
  ],
};

const code = `Нашла. Падает \`auth_refresh\`: токен в фикстуре живёт до полуночи по UTC, а ночная сборка идёт в 00:05.

\`\`\`
def test_refresh(client, token):
    resp = client.post("/auth/refresh", json={"token": token.value})
    assert resp.status_code == 200  # 401 после 00:00 UTC
    assert token.expires_at > now()
\`\`\`

Что предлагаю:
- в фикстуре брать срок от \`now()\`, а не от даты сборки;
- проверку срока в коде не трогать, она верная.

Правка в одну строку, тесты локально проходят.`;

const jira = [
  'смотрю список задач в Jira', 'отбираю задачи без движения за месяц', 'проверяю SIG-398', 'закрываю SIG-398 как дубль',
  'проверяю SIG-401', 'закрываю SIG-401', 'проверяю SIG-405', 'проверяю SIG-407', 'спрашиваю автора SIG-409',
  'проверяю SIG-410', 'закрываю SIG-410', 'проверяю SIG-412', 'закрываю SIG-412', 'проверяю SIG-415',
].map((doing, i) => deed(9, 3 + i, 0, doing, i === 6 ? {ok: false, outcome: 'нет доступа к проекту OPS'} : {read: !doing.startsWith('закрываю')}));

const jiraLines = [
  line('owner', 9, 2, 'Пройдись по всем открытым задачам в Jira и закрой устаревшие.'),
  line('sima', 9, 2, 'Хорошо, начну с самых старых.'),
];

const plan15 = [
  ['done', 'Открыть список задач в Jira'], ['done', 'Отобрать задачи без движения за месяц'], ['done', 'Проверить SIG-398: дубль SIG-377'],
  ['done', 'Закрыть SIG-398 как дубль'], ['done', 'Проверить SIG-401: сделано в релизе 2.14'], ['done', 'Закрыть SIG-401'],
  ['fail', 'Проверить SIG-405: нет доступа к проекту OPS'], ['done', 'Проверить SIG-407: ещё нужна'], ['stall', 'Спросить автора SIG-409, нужна ли она'],
  ['done', 'Проверить SIG-410: сделано'], ['done', 'Закрыть SIG-410'], ['now', 'Проверить SIG-412: последний коммит в марте'],
  ['wait', 'Закрыть SIG-412, если устарела'], ['wait', 'Проверить SIG-415'], ['wait', 'Собрать итог: что закрыла и почему'],
].map(([state, text]) => ({state, text}));

const planWork = [['done', 'Посмотреть сборки за ночь'], ['done', 'Прочитать журнал упавших тестов'], ['now', 'Найти коммит, после которого упали тесты'], ['wait', 'Предложить исправление']]
  .map(([state, text]) => ({state, text}));
const builds = 'Разберись, почему ночью падают сборки sample-web, и почини, если там просто';
const jiraGoal = 'Пройдись по всем открытым задачам в Jira и закрой устаревшие';
const goals = (...items) => ({type: 'goals', items: items.map((g, i) => ({id: i + 1, ...g}))});
const one = (text, steps, extra = {}) => goals({text, steps, shown: true, ...extra});

const choice = {
  type: 'asks',
  items: [{id: 4, kind: 'owner', text: 'Когда считать готовым?', options: ['Сборки зелёные три ночи подряд', 'Найдена и исправлена причина'], boundary: false, goal: 1}],
};
const answered = [
  line('owner', 10, 12, builds),
  line('sima', 10, 12, 'Когда считать готовым? А - сборки зелёные три ночи подряд, Б - найдена и исправлена причина.', {ask: 4}),
  line('owner', 10, 13, 'Б, но сначала спроси Ольгу', {quote: 'Когда считать готовым?'}),
  line('sima', 10, 13, 'Хорошо, спрошу Ольгу и начну.'),
];

const MARK = 'Перед этим читала задачу SIG-7 в Jira - проверь, что это нужно тебе.';
const SUMMARY = 'Нашла коммит 4f2a1c: после него токен в фикстуре живёт до полуночи. Код проверки не трогала.';
const fork = {
  type: 'asks',
  items: [{
    id: 5, kind: 'owner', goal: 1, note: MARK, warned: true, boundary: false, summary: SUMMARY,
    text: `${SUMMARY}\nКак чиним?\n${MARK}\nА - Правлю фикстуру\nБ - Сначала спросить Ольгу\nВ - Только описать`,
    options: ['Правлю фикстуру', 'Сначала спросить Ольгу', 'Только описать'],
    texts: ['Правь фикстуру: срок токена от now(), проверку срока в коде не трогай.', 'Сначала спроси Ольгу, её ли это фикстура, потом чини.', 'Ничего не правь, опиши причину и как починить.'],
  }],
};
const offerGoal = {
  type: 'asks',
  items: [{
    id: 6, kind: 'owner', note: MARK, warned: true, boundary: true,
    text: `Взять это целью?\n${MARK}\nОшибки оплаты в sample-web ушли\nГотово, когда: сутки без ошибки в Sentry`,
    offer: {title: 'Взять целью: ошибки оплаты в sample-web ушли', why: 'Готово, когда: сутки без ошибки в Sentry.'},
  }],
};
const offerExplore = {
  type: 'asks',
  items: [{
    id: 7, kind: 'owner',
    text: 'Поставить задание по делу «что держит память nimbus-web»?\n«Утечка памяти»\nИсполнитель: GLM; репозиторий: web; вид: explore\n\nРазрешить?',
    offer: {title: 'Разведка: утечка памяти в nimbus-web', why: 'По делу «что держит память nimbus-web», в web. Спрашиваю, потому что инициатива на паузе до 18:00.'},
  }],
};
const foreignAnswered = [
  line('owner', 10, 12, builds),
  line('sima', 10, 12, 'Взять это целью? Готово, когда: ночные сборки sample-web зелёные три ночи подряд.', {ask: 5}),
  line('owner', 10, 13, 'А', {quote: 'Взять это целью?\nГотово, когда: ночные сборки sample-web зелёные три ночи подряд'}),
  line('sima', 10, 13, 'Беру целью.'),
];

const gitlab = (m, s, doing, extra = {}) => deed(10, m, s, doing, {place: 'в GitLab', ...extra});
const grouped = [
  deed(10, 12, 10, 'смотрю календарь', {place: 'в календаре'}),
  gitlab(12, 20, 'открываю MR !415'),
  gitlab(12, 30, 'смотрю сборки MR !415', {ok: false, outcome: 'нет доступа к проекту OPS'}),
  gitlab(12, 40, 'читаю журнал сборки 48211'),
  gitlab(12, 50, 'смотрю коммиты за ночь', {outcome: 'нашла 4'}),
  deed(10, 13, 0, 'вспоминаю, что решили про токен', {place: 'в памяти'}),
  deed(10, 13, 5, 'записываю итог', {place: 'в памяти', read: false}),
];

export const NOW = at(10, 14);

const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
const picture = {type: 'picture', name: 'shot.png', image: {mime: 'image/png', data: PNG}};


export const MOMENTS = {
  work: {events: [history(ask, [...morning, ...work]), working('ищу коммит, после которого упали тесты')], busyFor: 42},
  ask: {events: [history(ask, [...morning, ...work]), idle, asks]},
  empty: {events: [history([]), idle]},
  offline: {
    events: [history([...ask, line('owner', 10, 31, 'Что там с ночными сборками?'), {...line('sima', 10, 31, 'Не отправилось: платформа не ответила.'), kind: 'failure', retry: true}], [...morning, ...work]), idle],
    down: 'Нет связи с сервером. Переподключаюсь…',
  },
  long: {events: [history([line('owner', 10, 40, 'Покажи, где падает.'), line('sima', 10, 41, code)]), idle]},
  steps: {events: [history(jiraLines, jira), working('проверяю SIG-412')], busyFor: 72},
  planned: {events: [history(jiraLines), working('проверяю SIG-412'), one(jiraGoal, plan15)], busyFor: 72},
  plannedOpen: {events: [history(jiraLines), working('проверяю SIG-412'), one(jiraGoal, plan15)], busyFor: 72, open: true},
  goal: {events: [history(ask, morning), working('ищу коммит, после которого упали тесты'), one(builds, planWork)], busyFor: 42},
  paused: {events: [history(ask, morning), idle, one(builds, planWork.slice(0, 3).map(s => ({...s, state: 'done'})), {state: 'paused'})]},
  secret: {events: [history(ask, morning), idle, {type: 'secret', waiting: 'GitLab'}], secretText: 'token-1234567890'},
  quick: {events: [history(ask, morning), idle, {type: 'quick', items: ['Да, чини', 'Покажи журнал упавших тестов', 'Только опиши, MR не открывай']}]},
  attached: {events: [history(ask, morning), idle], image: `data:image/png;base64,${PNG}`, text: 'Вот что пишет сборка'},
  recheck: {events: [history(ask, morning), working('ищу коммит'), {type: 'draft', text: 'Нашла коммит 4f2a1c: после него токен в тесте живёт до полуночи.'}, {type: 'draft', recheck: true}]},
  unread: {events: [history([...ask, line('sima', 10, 30, 'Нашла причину: токен в фикстуре живёт до полуночи по UTC.'), line('sima', 10, 31, 'Исправление готово, тесты проходят.')], morning), idle], divider: at(10, 30)},
  picture: {events: [history([line('owner', 10, 40, 'Вот что пишет сборка', {image: 'shot.png'}), line('sima', 10, 41, 'Вижу: падает auth_refresh.')]), idle, picture]},
  tall: {events: [history(ask, morning), idle], text: 'Посмотри, что с ночными сборками sample-web: вчера падали три раза подряд, и разберись, не связано ли это с новым токеном в auth_refresh'},
  offlineNarrow: {events: [history(ask, morning), idle], down: 'Нет связи с сервером. Переподключаюсь…', name: 'Серафима Михайловна'},
  limit: {events: [history(jiraLines), idle, one(jiraGoal, plan15.slice(0, 11), {state: 'limit'})]},
  stuck: {events: [history(jiraLines), idle, one(jiraGoal, plan15.slice(0, 9), {state: 'stuck', why: 'нет доступа к проекту OPS'})]},
  goals: {events: [history(ask, morning), working('ищу коммит, после которого упали тесты'), goals(
    {text: jiraGoal, steps: plan15.slice(0, 12)},
    {text: builds, steps: planWork, shown: true},
    {text: 'Подготовь отчёт по релизу к пятнице', state: 'paused'},
  )], busyFor: 42},
  goalMode: {events: [history(ask, morning), idle, one(builds, planWork)], goalMode: true, text: 'Закрой устаревшие задачи в Jira до пятницы'},
  choice: {events: [history(ask, morning), idle, one(builds, [planWork[0], {state: 'you', text: 'Узнать, когда считать готовым'}, ...planWork.slice(1, 3).map(s => ({...s, state: 'wait'}))]), choice]},
  quote: {events: [history(answered), idle]},
  fork: {events: [history(ask, morning), idle, one(builds, planWork), fork], focus: '.s-choices [role="option"]:nth-child(2)'},
  offerGoal: {events: [history(ask, morning), idle, offerGoal]},
  offerExplore: {events: [history(ask, morning), idle, offerExplore]},
  foreignQuote: {events: [history(foreignAnswered), idle]},
  queue: {
    events: [
      history([...ask, line('owner', 10, 13, 'И глянь заодно, что с релизом sample-web в пятницу, его тоже двигали')], [...morning, ...work]),
      working('ищу коммит, после которого упали тесты'), {type: 'queued', lines: [at(10, 13)]},
    ],
    busyFor: 42,
  },
  grouped: {events: [history(ask, grouped), idle]},
  groupedOpen: {events: [history(ask, grouped), idle], click: '.s-deeds .s-fold'},
};
