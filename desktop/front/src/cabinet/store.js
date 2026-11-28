import {inject, reactive, watch} from 'vue';

export const GROUPS = [
  ['Работа', [['cases', 'Дела', 'cases'], ['journal', 'Журнал', 'journal']]],
  ['Как Сима себя ведёт', [['attention', 'Внимание', 'attention'], ['trust', 'Доверие', 'trust'], ['skills', 'Навыки', 'skills']]],
  ['Память', [['knowledge', 'Знания', 'knowledge']]],
  ['Сима и робот', [['body', 'Робот', 'body'], ['sima', 'Сима', 'sima']]],
];
export const SECTIONS = GROUPS.flatMap(([, items]) => items);

export const PARTS = {
  cases: ['Ждут тебя', 'Открытые', 'Напоминания', 'Пауза', 'Приёмка', 'Закрытые недавно', 'Раннеры'],
  journal: ['Сегодня', 'Вчера', 'Раньше'],
  attention: ['Расписание', 'Сегодня', 'Норма обращений', 'Промолчала'],
  trust: ['Ступени', 'Правила', 'Критичное', 'Отклонённые'],
  skills: ['Протоколы', 'Навыки', 'Роли', 'Подключения'],
  knowledge: ['На решение', 'Заметки', 'О тебе'],
  body: ['Связь и голос', 'Реплики', 'Голос с мака'],
  sima: ['Польза', 'Платформа', 'GitLab', 'Копии', 'Промпты'],
};
export const PAGE = 20;

const KEY = Symbol('cabinet');
export const useCabinet = () => inject(KEY);

export function createCabinet({connect, tauri}) {
  const state = reactive({
    section: 'cases',
    overview: null,
    notes: [],
    query: '',
    draft: null,
    find: '',
    found: [],
    lit: null,
    entries: '',
    shown: {notes: PAGE, journal: PAGE},
    hears: false,
    voice: null,
    note: null,
    down: null,
    opened: new Set(),
    epoch: 0,
  });
  let noteTimer;
  let poll;

  function flash(text, bad) {
    state.note = {text, bad};
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { state.note = null; }, 5000);
  }


  function fail(text) {
    flash(text, true);
    state.epoch++;
  }

  const act = (payload, failed = 'Нет связи с сервером, действие не ушло.') => send({type: 'act', ...payload}).then(ok => {
    if (!ok) flash(failed, true);
    return ok;
  });


  function search(typed) {
    state.query = typed;
    state.draft = null;
    state.shown.notes = PAGE;
    send({type: 'memory', query: typed.trim()});
  }

  let finding;
  watch(() => state.find.trim(), q => {
    clearTimeout(finding);
    state.found = [];
    if (q) finding = setTimeout(() => send({type: 'memory', query: q}), 200);
  });


  let unpending;
  let lits = 0;
  function reveal(r) {
    if (r.note) search(state.find.trim());
    if (r.section === 'journal') {
      state.shown.journal = Infinity;
      state.entries = '';
    }
    const lit = {...(r.id ? {id: r.id} : {part: r.part}), n: ++lits};
    state.lit = lit;
    clearTimeout(unpending);
    unpending = setTimeout(() => { if (state.lit && state.lit.n === lit.n) state.lit = null; }, 3000);
    state.find = '';
    state.section = r.section;
  }

  function loadVoice() {
    Promise.all([tauri.core.invoke('mic_settings'), tauri.core.invoke('mic_devices').catch(() => [])])
      .then(([mic, devices]) => { state.voice = {mic, devices}; }, console.error);
  }

  function saveMic(change) {
    tauri.core.invoke('set_mic', {mic: {...state.voice.mic, ...change}}).catch(why => fail(String(why)));
  }

  function open(url) {
    tauri.core.invoke('plugin:opener|open_url', {url}).catch(console.error);
  }

  function handle(ev) {
    switch (ev.type) {
      case 'hello':
        state.note = null;
        state.down = null;
        state.hears = !!ev.hears;
        send({type: 'cabinet'});
        send({type: 'memory', query: state.query.trim()});
        break;
      case 'cabinet':
        clearTimeout(poll);
        if (ev.backup && ev.backup.running) poll = setTimeout(() => send({type: 'cabinet'}), 3000);
        state.overview = ev;
        break;
      case 'memory':
        if (ev.query === state.query.trim()) state.notes = ev.notes;
        if (ev.query && ev.query === state.find.trim()) state.found = ev.notes;
        break;
      case 'refused':
        flash(ev.message, true);
        break;
      case 'acted':
        if (ev.ok) flash(ev.message, false);
        else fail(ev.message);
        if (state.section === 'knowledge') send({type: 'memory', query: state.query.trim()});
        break;
    }
  }

  const send = connect(handle, why => { state.down = why; });

  watch(() => state.section, id => {
    state.shown = {notes: PAGE, journal: state.lit ? state.shown.journal : PAGE};
    if (id === 'body') state.voice = null;
    if (id === 'knowledge') send({type: 'memory', query: state.query.trim()});
    send({type: 'cabinet'});
  });
  watch(() => [state.section, state.hears, state.voice], () => {
    if (state.section === 'body' && state.hears && !state.voice) loadVoice();
  });
  tauri.event.listen('mic-settings', e => {
    if (state.voice) state.voice = {...state.voice, mic: e.payload};
  });

  function focused() {
    send({type: 'cabinet'});
    if (state.section === 'body' && state.hears) loadVoice();
    if (state.section === 'knowledge') send({type: 'memory', query: state.query.trim()});
  }

  const opened = title => state.opened.has(title);
  const fold = (title, on) => (on ? state.opened.add(title) : state.opened.delete(title));

  return {key: KEY, state, send, act, flash, search, reveal, saveMic, open, opened, fold, focused, handle};
}
