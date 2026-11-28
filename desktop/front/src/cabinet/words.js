import WORDS from '../words.json';

export const when = at => {
  const d = new Date(at);
  return isNaN(d) ? at : d.toLocaleString('ru-RU', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
};

export const stateOf = c => c.stop ? `${c.state} (${c.stop})` : (c.state || WORDS.state.working);

export const attemptTitle = a => `${a.kind || WORDS.kind.attempt} ${a.assignee}: ${a.goal} · ${stateOf(a)}`;

export const span = m => m < 60 ? `${m} мин` : m < 1440 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : `${Math.floor(m / 1440)} д ${Math.floor(m % 1440 / 60)} ч`;

export const size = b => (b < 1048576 ? `${(b / 1024).toFixed(1)} КБ` : `${(b / 1048576).toFixed(1)} МБ`).replace('.', ',');

export const held = a => [a.key && `задание ${a.key}`, a.lease && `держит ${a.lease}`].filter(Boolean).join(' · ');

export const stopped = c => c.status === 'with_owner' && c.holder !== 'owner';

export const waits = c => !c.closed && (c.awaiting || stopped(c));

const dayStart = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

export const DAYS = [['today', 'Сегодня'], ['yesterday', 'Вчера'], ['earlier', 'Раньше']];

export function day(at, now = new Date()) {
  const d = new Date(at);
  if (isNaN(d)) return 'earlier';
  const ago = Math.round((dayStart(now) - dayStart(d)) / 86400000);
  return ago <= 0 ? 'today' : ago === 1 ? 'yesterday' : 'earlier';
}

export function clock(at, now = new Date()) {
  const d = new Date(at);
  if (isNaN(d)) return at;
  const time = d.toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'});
  return day(at, now) === 'earlier' ? `${d.toLocaleDateString('ru-RU', {day: '2-digit', month: '2-digit'})}, ${time}` : time;
}

export const failed = j => j.kind === 'action' && !j.ok;

export function deed(j) {
  if (j.kind !== 'action') return `${j.word}: ${j.what}`;
  const step = j.doing || j.what;
  if (j.outcome) return `${step} - ${j.outcome}`;
  return failed(j) ? `${step} - ошибка` : step;
}
