import {DAYS, clock, day, deed, waits} from './words.js';

export const hit = {
  case: c => `case:${c.id}`,
  reminder: r => `reminder:${r.id}`,
  schedule: l => `schedule:${l.label}`,
  limit: l => `limit:${l.key}`,
  silent: r => `silent:${r.at}|${r.source}|${r.what}`,
  trust: t => `trust:${t.key}`,
  rule: r => `rule:${r}`,
  critical: w => `critical:${w}`,
  refused: r => `refused:${r.id}`,
  protocol: p => `protocol:${p.name}`,
  skill: s => `skill:${s.id}`,
  role: r => `role:${r.id}`,
  connector: c => `connector:${c.id}`,
  voice: label => `voice:${label}`,
  note: n => `note:${n.id}`,
  profile: () => 'profile',
  entry: j => `entry:${j.at}|${j.key}|${j.args}|${j.what}`,
};

const VOICE = ['Голос с мака', 'Микрофон', 'Язык', 'Держать для записи'];
const LIMITS = {interruptions: ['attention', 'Норма обращений'], merge_requests: ['sima', 'GitLab']};

function places(o, hears) {
  const cases = o.cases || [];
  const casePart = c => c.closed ? 'Закрытые недавно' : waits(c) ? 'Ждут тебя' : 'Открытые';
  return [
    ...cases.map(c => ({id: hit.case(c), kind: 'Дело', section: 'cases', part: casePart(c), text: c.goal})),
    ...(o.reminders || []).map(r => ({id: hit.reminder(r), kind: 'Напоминание', section: 'cases', part: 'Напоминания', text: r.note})),
    ...((o.schedule && o.schedule.lines) || []).map(l => ({id: hit.schedule(l), kind: 'Расписание', section: 'attention', part: 'Расписание', text: `${l.label} · ${l.value}`})),
    ...(o.limits || []).map(l => {
      const [section, part] = LIMITS[l.key] || ['sima', 'Платформа'];
      return {id: hit.limit(l), kind: 'Настройка', section, part, text: `${l.title} · ${l.value}`};
    }),
    ...((o.day && o.day.rows) || []).map(r => ({id: hit.silent(r), kind: 'Промолчала', section: 'attention', part: 'Промолчала', text: r.what})),
    ...(o.trust || []).map(t => ({id: hit.trust(t), kind: 'Ступень', section: 'trust', part: 'Ступени', text: t.title})),
    ...(o.rules || []).map(r => ({id: hit.rule(r), kind: 'Правило', section: 'trust', part: 'Правила', text: r})),
    ...(o.critical || []).map(w => ({id: hit.critical(w), kind: 'Критичное', section: 'trust', part: 'Критичное', text: w})),
    ...(o.refused || []).map(r => ({id: hit.refused(r), kind: 'Отклонённое', section: 'trust', part: 'Отклонённые', text: r.title})),
    ...(o.protocols || []).map(p => ({id: hit.protocol(p), kind: 'Протокол', section: 'skills', part: 'Протоколы', text: `${p.name} · ${p.on}`})),
    ...(o.skills || []).map(s => ({id: hit.skill(s), kind: 'Навык', section: 'skills', part: 'Навыки', text: [s.name, s.description].filter(Boolean).join(' · ')})),
    ...(o.roles || []).map(r => ({id: hit.role(r), kind: 'Роль', section: 'skills', part: 'Роли', text: r.name})),
    ...(o.connectors || []).map(c => ({id: hit.connector(c), kind: 'Подключение', section: 'skills', part: 'Подключения', text: c.name})),
    ...(hears ? VOICE.map(label => ({id: hit.voice(label), kind: 'Настройка', section: 'body', part: 'Голос с мака', text: label})) : []),
    ...(o.profile ? [{id: hit.profile(), kind: 'О тебе', section: 'knowledge', part: 'О тебе', text: o.profile}] : []),
  ];
}

const LAST = {knowledge: 1, journal: 2};


export function find(query, {overview, notes, hears, sections, parts}) {
  const q = query.trim().toLowerCase();
  if (!q || !overview) return [];
  const order = sections.map(([id]) => id);
  const titled = sections.flatMap(([id, title]) => [
    {id: null, kind: '', section: id, part: null, text: title},
    ...(parts[id] || []).map(part => ({id: null, kind: '', section: id, part, text: part})),
  ]);
  const entries = [...(overview.journal || [])].reverse().map(j => ({id: hit.entry(j), kind: 'Запись', section: 'journal', part: new Map(DAYS).get(day(j.at)), text: deed(j), at: clock(j.at)}));
  const memory = notes.map(n => ({id: hit.note(n), kind: 'Заметка', section: 'knowledge', part: 'Заметки', text: n.text, note: n}));
  const found = [...titled, ...places(overview, hears), ...entries].filter(x => x.text.toLowerCase().includes(q));
  return [...found, ...memory]
    .map((x, i) => [x, (LAST[x.section] || 0) * 100 + order.indexOf(x.section), i])
    .sort((a, b) => a[1] - b[1] || a[2] - b[2])
    .map(([x]) => x)
    .slice(0, 20);
}
