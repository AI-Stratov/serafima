import {computed, inject, nextTick, reactive, shallowRef, watch} from 'vue';
import WORDS from '../words.json';

const KEY = Symbol('panel');
export const usePanel = () => inject(KEY);

const MOOD = {thinking: 'думает…', working: 'работает', talking: '', done: '', trouble: 'что-то не так', tired: 'устала', asleep: 'спит', waiting: ''};
export const BUTTONS = {owner: [['deny', WORDS.choice.deny], ['approve', WORDS.choice.approve, true]]};

export const HEARD = WORDS.heard;

export const BROKEN = new Set(['failure', 'offline']);
const GROUP_WITHIN = 10 * 60 * 1000;

const FEED_KEEP = 600;

const MAX_TEXT = 64 * 1024;
const MAX_IMAGE = 8 * 1024 * 1024;
export const IMAGE_KINDS = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
const ACTIVE_EVERY = 60 * 1000;
const HOLD_TIP = 'Нажми и держи, чтобы записать. Правый клик - настройки микрофона';
const CLICK_TIP = 'Нажми, чтобы записать, и ещё раз, чтобы закончить. Правый клик - настройки микрофона';

const GOAL_COMMAND = /^\/цель(?:\s+(\S[\s\S]*))?$/;
export const LETTERS = 'АБВГДЕЖЗИК';
const LOOKALIKE = {A: 'А', B: 'В', E: 'Е', K: 'К'};


function bare(text, options) {
  const t = text.trim().replace(/[.!) ]+$/, '').replace(/^[«»"]+|[«»"]+$/g, '').trim();
  if ([...t].length === 1) {
    const c = t.toUpperCase();
    const i = LETTERS.indexOf(LOOKALIKE[c] ?? c);
    return i >= 0 && i < options;
  }
  return options === 0 && ['да', 'нет'].includes(t.toLowerCase());
}

export const time = at => new Date(at).toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'});
const capital = text => text.charAt(0).toUpperCase() + text.slice(1);


function doing(ev) {
  const w = ev.wait;
  if (w?.attempt) {
    const count = w.attempt > 1 ? ` (${w.attempt} из ${w.of})` : '';
    return w.reserve ? `Платформа не отвечает, пробует запасную модель${count}` : `Платформа не отвечает, пробует ещё${count}`;
  }
  return ev.mood === 'working' && ev.note ? capital(ev.note) : 'Думает';
}

const readText = file => new Promise(done => {
  const reader = new FileReader();
  reader.onload = () => done(String(reader.result));
  reader.readAsText(file);
});

export function createPanel({connect, tauri, pictureStore}) {
  const state = reactive({
    name: 'Серафима',
    hears: false,
    down: null,
    loaded: false,
    items: [],
    busy: null,
    status: '',
    divider: null,
    asks: [],
    askAt: 0,
    chosen: new Set(),
    retried: new Set(),
    quick: [],
    note: null,
    text: '',
    image: null,
    keys: null,
    secret: null,
    secretText: '',
    srcs: {},
    mic: {on: false, wait: false, level: 0, hold: true, title: HOLD_TIP},
    menu: null,
    setup: {open: false, manual: false, key: '', url: '', print: '', token: '', tokenHint: '', error: ''},
    goals: [],

    goalAt: null,
    goalMode: false,

    tuning: null,

    queued: [],
    stepsOpen: false,
    focus: 0,
  });
  const feed = shallowRef(null);
  let menus = 0;
  const pictures = pictureStore();

  let noteTimer = null;
  function note(text, bad = false) {
    state.note = {text, bad};
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { state.note = null; }, 8000);
  }

  function handle(ev) {
    switch (ev.type) {
      case 'hello':
        seenSent = '';
        state.down = null;
        state.queued = [];
        pictures.unask();
        state.name = ev.persona.name;
        state.hears = !!ev.hears;
        break;
      case 'persona': state.name = ev.name; break;
      case 'state': setState(ev); break;
      case 'history': history(ev); break;
      case 'said':
        if (ev.from !== 'owner') showDraft(null);
        else pinned = true;
        append(lineItem(ev));
        break;
      case 'draft': ev.recheck ? recheckDraft() : showDraft(ev.text); break;
      case 'did':
        addDeed(state.items, ev);
        trim();
        break;
      case 'asks': showAsks(ev.items); break;
      case 'goals': showGoals(ev.items); break;
      case 'quick': state.quick = ev.items; break;
      case 'queued': state.queued = ev.lines; break;
      case 'secret': showSecret(ev.waiting); break;
      case 'keys': showKeys(ev.items); break;
      case 'refused':
        typed = '';
        note(ev.message, true);
        break;
      case 'picture': showPicture(ev); break;
      case 'sound': showSound(ev); break;
      case 'transcript': heard(ev); break;
      case 'unread': showUnread(ev); break;
    }
  }

  const send = connect(handle, why => { state.down = why; }, showSetup);
  const failed = text => ok => {
    if (!ok) note(text, true);
    return ok;
  };

  let pinned = true;

  function toBottom() {
    const el = feed.value;
    if (el) el.scrollTop = el.scrollHeight;
    pinned = true;
  }

  function follow() {
    if (pinned) toBottom();
  }

  function scrolled() {
    const el = feed.value;
    pinned = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    closeMenu();
    markSeen();
  }

  const settled = () => nextTick(() => {
    follow();
    markSeen();
  });

  function want(name) {
    if (!name || pictures.get(name) !== undefined) return;
    pictures.ask(name);
    send({type: 'picture', name}).then(ok => { if (!ok) pictures.drop(name); });
  }


  function keepShown() {
    const names = new Set(state.items.map(i => i.line?.image).filter(Boolean));
    pictures.keep(names);
    for (const name of Object.keys(state.srcs)) if (!names.has(name)) delete state.srcs[name];
  }

  function showPicture(ev) {
    const src = ev.image ? `data:${ev.image.mime};base64,${ev.image.data}` : '';
    if (pictures.put(ev.name, src)) state.srcs[ev.name] = src;
  }

  function trim() {
    let pictured = false;
    while (state.items.length > FEED_KEEP) pictured ||= !!state.items.shift().line?.image;
    if (pictured) keepShown();
    settled();
  }


  const lineItem = line => ({key: `l:${line.at}:${line.from}`, line});

  function append(item) {
    want(item.line?.image);
    state.items.push(item);
    trim();
  }


  function addDeed(items, d) {
    const last = items.at(-1);
    if (last?.deeds && last.origin === d.origin && new Date(d.at) - new Date(last.at) < GROUP_WITHIN) {
      last.deeds.push(d);
      return;
    }
    const occasion = d.occasion ?? (d.talk ? '' : d.origin);
    items.push({key: `d:${d.at}:${d.origin}`, origin: d.origin, at: d.at, head: occasion ? `${time(d.at)} · ${occasion}:` : time(d.at), deeds: [d]});
  }

  function history(ev) {
    const list = [];
    const all = [...ev.lines.map(l => ({at: l.at, line: l})), ...ev.deeds.map(d => ({at: d.at, deed: d}))].sort((a, b) => a.at.localeCompare(b.at));
    for (const i of all) {
      if (i.line) list.push(lineItem(i.line));
      else addDeed(list, i.deed);
    }
    const stay = pinned ? null : feed.value?.scrollTop;
    state.items = list;
    state.loaded = true;
    for (const i of list) want(i.line?.image);
    keepShown();
    if (state.divider && !list.some(i => i.line?.at === state.divider)) state.divider = null;
    nextTick(() => {
      if (stay == null) toBottom();
      else feed.value.scrollTop = stay;
      markSeen();
    });
  }

  const draftAt = () => state.items.findIndex(i => i.draft);

  function showDraft(text) {
    const at = draftAt();
    if (text == null) {
      if (at >= 0) state.items.splice(at, 1);
      return;
    }
    if (at < 0) append({key: 'draft', draft: true, line: {at: new Date().toISOString(), from: 'sima', text}});
    else Object.assign(state.items[at], {recheck: false, line: {...state.items[at].line, text}});
    settled();
  }

  function recheckDraft() {
    const at = draftAt();
    if (at < 0) return;
    state.items[at].recheck = true;
    settled();
  }

  let lastState = null;
  let pausedTimer = null;


  function paused(ev) {
    const until = ev.wait?.until ? ev.wait.until * 1000 : 0;
    clearTimeout(pausedTimer);
    if (until <= Date.now()) return '';
    pausedTimer = setTimeout(() => setState(lastState), until - Date.now() + 500);
    return `Платформа не отвечала: Сима повторит после ${time(until)}.`;
  }

  function setState(ev) {
    lastState = ev;
    const busy = ev.mood === 'thinking' || ev.mood === 'working' || !!ev.wait?.attempt;
    if (busy) {
      state.busy = {since: state.busy?.since ?? Date.now(), label: doing(ev)};
      settled();
    } else {
      state.busy = null;
    }
    const mood = busy ? '' : MOOD[ev.mood] ?? '';
    const later = busy ? '' : paused(ev);
    state.status = later || (!mood ? '' : ev.mood === 'trouble' ? capital(mood) : `${state.name} ${mood}`);
  }


  const aside = new Map();

  function showAsks(items) {
    const current = state.asks[state.askAt]?.id;
    for (const id of aside.keys()) if (!items.some(a => a.id === id)) aside.delete(id);
    items = items.filter(a => !aside.has(a.id));
    state.asks = items;
    state.askAt = Math.max(0, items.findIndex(a => a.id === current));
  }

  function nextAsk() {
    answering = null;
    state.askAt = (state.askAt + 1) % state.asks.length;
  }


  let shownGoal = null;
  function showGoals(items) {
    const shown = (items.find(g => g.shown) ?? items[0])?.id ?? null;
    if (shown !== shownGoal || !items.some(g => g.id === state.goalAt)) state.goalAt = shown;
    shownGoal = shown;
    state.goals = items;
  }

  const goal = computed(() => state.goals.find(g => g.id === state.goalAt) ?? null);

  function nextGoal() {
    const i = state.goals.findIndex(g => g.id === state.goalAt);
    state.goalAt = state.goals[(i + 1) % state.goals.length].id;
  }

  function pauseGoal(pause) {
    send({type: pause ? 'pause_goal' : 'resume_goal', id: goal.value.id}).then(failed('Нет связи с сервером.'));
  }


  let answering = null;
  let seen = null;
  watch(() => state.text, () => { seen = state.asks[state.askAt]?.id ?? null; });


  function replying(text) {
    if (state.goalMode) return null;
    const ask = id => (id == null || state.chosen.has(id) ? null : state.asks.find(a => a.id === id) ?? aside.get(id));
    if (ask(answering)) return answering;
    const shown = ask(seen);
    return shown && bare(text, shown.options?.length ?? 0) ? shown.id : null;
  }

  function replyTo(id) {
    closeMenu();
    const i = state.asks.findIndex(a => a.id === id);
    if (i < 0) return;
    state.askAt = i;
    state.goalMode = false;
    answering = id;
    focusInput();
  }

  function goalMode(on) {
    closeMenu();
    state.goalMode = on;
    if (on) answering = null;
    focusInput();
  }


  function pick(ask, i) {
    send({type: 'chat', text: ask.options[i], reply_to: ask.id, option: i}).then(ok => {
      if (!ok) return note('Нет связи с сервером, ответ не ушёл.', true);
      state.chosen.add(ask.id);
      if (answering === ask.id) answering = null;
      toBottom();
    });
  }

  function tune(ask) {
    replyTo(ask.id);
    state.tuning = ask.id;
  }

  function dismiss(ask) {
    aside.set(ask.id, ask);
    showAsks(state.asks);
    answering = ask.id;
    state.goalMode = false;
    focusInput();
  }

  function choose(ask, choice) {
    send({type: 'choose', id: ask.id, choice}).then(ok => {
      if (ok) state.chosen.add(ask.id);
      else note('Нет связи с сервером, ответ не ушёл.', true);
    });
  }

  function retry(at) {
    return send({type: 'retry', at}).then(ok => {
      if (ok) state.retried.add(at);
      else note('Нет связи с сервером, повтор не ушёл.', true);
    });
  }

  function forgetSecret(at) {
    send({type: 'forget_secret', at}).then(failed('Нет связи с сервером.'));
  }

  function closeMenu() {
    state.menu = null;
  }

  function showMenu(x, y, items, bottom) {
    closeMenu();
    state.menu = {id: ++menus, x, y, bottom, items};
  }

  function secretMenu(x, y, at) {
    showMenu(x, y, [{lock: true, text: 'Это был секрет: убрать из истории и памяти', run: () => { closeMenu(); forgetSecret(at); }}]);
  }

  function replyMenu(x, y, id) {
    showMenu(x, y, [{text: 'Ответить', run: () => replyTo(id)}]);
  }


  function addMenu(x, bottom, pick) {
    showMenu(x, 0, [
      {text: 'Картинка', run: () => { closeMenu(); pick(); }},
      {text: 'Цель', run: () => goalMode(true)},
    ], bottom);
  }

  function open(url) {
    tauri.core.invoke('plugin:opener|open_url', {url}).catch(console.error);
  }


  const sounds = new Map();
  let wanted = null;
  let playing = null;

  function play(src) {
    playing?.pause();
    playing = new Audio(src);
    playing.play().catch(() => note('Звук не играет.', true));
  }

  function clip(sound) {
    const src = sounds.get(sound);
    if (src) return play(src);
    if (src === '') return note('Этого звука на сервере уже нет.');
    wanted = sound;
    send({type: 'sound', name: sound});
  }

  function showSound(ev) {
    const src = ev.sound ? `data:${ev.sound.mime};base64,${ev.sound.data}` : '';
    sounds.set(ev.name, src);
    if (wanted !== ev.name) return;
    wanted = null;
    if (src) play(src);
    else note('Этого звука на сервере уже нет.');
  }


  let heardText = null;
  let sending = false;
  const focusInput = () => { state.focus++; };


  function submit(now = false) {
    const text = state.text.trim();
    const sent = state.image;
    const shown = state.asks[state.askAt];
    if (now && !text && !sent && shown?.options?.length && !state.chosen.has(shown.id)) return pick(shown, 0);
    if (sending || (!text && !sent)) return;
    if (new TextEncoder().encode(text).length > MAX_TEXT) {
      note(`Сообщение больше ${MAX_TEXT / 1024} КБ, такое не отправить. Сократи его.`, true);
      return;
    }
    const command = state.goalMode ? null : text.match(GOAL_COMMAND);
    if (command && !command[1]) {
      state.text = '';
      return goalMode(true);
    }
    const aimed = state.goalMode || !!command;
    if (aimed && !text) return;
    const spoken = !sent && heardText !== null && text === heardText;
    const reply = replying(text);
    let msg;
    if (aimed) msg = {type: 'chat', text: command ? command[1] : text, goal: true};
    else if (sent) msg = {type: 'image', mime: sent.mime, data: sent.data, caption: text || null};
    else msg = {type: 'chat', text, ...(spoken && {voice: true}), ...(reply !== null && {reply_to: reply})};
    sending = true;
    send(msg).then(ok => {
      sending = false;
      if (!ok) return note(aimed ? 'Нет связи с сервером, цель не ушла.' : 'Нет связи с сервером, сообщение не ушло.', true);
      heardText = null;
      toBottom();
      if (state.text.trim() === text) state.text = '';
      if (reply === answering) answering = null;
      if (reply === state.tuning) state.tuning = null;
      if (aimed) state.goalMode = false;
      else if (state.image === sent) detach();
    });
  }

  const say = text => send({type: 'chat', text}).then(failed('Нет связи с сервером, сообщение не ушло.'));

  function attachImage(file) {
    if (!file) return;
    if (!IMAGE_KINDS.includes(file.type)) return note('Подходят картинки PNG, JPEG, WebP и GIF.', true);
    if (file.size > MAX_IMAGE) return note(`Картинка больше ${MAX_IMAGE / 1024 / 1024} МБ, такую не отправить.`, true);
    const reader = new FileReader();
    reader.onload = () => {
      if (state.image) URL.revokeObjectURL(state.image.url);
      state.image = {mime: file.type, data: String(reader.result).split(',')[1], url: URL.createObjectURL(file)};
      focusInput();
    };
    reader.readAsDataURL(file);
  }

  function detach() {
    if (state.image) URL.revokeObjectURL(state.image.url);
    state.image = null;
  }

  let typed = '';
  let waitingFor = null;

  function showSecret(waiting) {
    if (waiting !== waitingFor) state.secretText = '';
    waitingFor = waiting;
    state.secret = waiting;
    if (waiting) {
      closeKeys();
      if (typed) {
        state.secretText = typed;
        if (state.text.trim() === typed) state.text = '';
      }
    }
    typed = '';
  }

  const closeKeys = () => { state.keys = null; };

  function showKeys(items) {
    state.keys = items;
  }

  function toggleKeys() {
    if (state.keys) return closeKeys();
    send({type: 'keys'}).then(failed('Нет связи с сервером.'));
  }

  function pickKey(k) {
    typed = state.text.trim();
    send({type: 'expect_secret', connector: k.id}).then(ok => {
      if (ok) return;
      typed = '';
      note('Нет связи с сервером.', true);
    });
  }

  function newConnection() {
    closeKeys();
    if (state.text.trim()) note('Набранное убрано из строки ввода, чтобы не попасть в разговор. Когда появится поле для секрета, вставь секрет туда заново.');
    state.text = 'Подключи ';
    focusInput();
  }

  function sendSecret(text) {
    if (!text.trim()) return;
    if (new TextEncoder().encode(text).length > MAX_TEXT) return note('Это слишком большое для секрета. Проверь, тот ли файл.', true);
    send({type: 'secret', text}).then(ok => {
      if (ok) state.secretText = '';
      else note('Нет связи с сервером, секрет не ушёл.', true);
    });
  }

  const secretFile = file => file && readText(file).then(sendSecret);
  const cancelSecret = () => send({type: 'cancel_secret'});

  let recording = false;
  let starting = null;

  let asking = false;
  let hold = true;

  const micSettings = () => tauri.core.invoke('mic_settings').catch(() => ({device: null, language: 'auto', hold: true}));

  function holdMode(on) {
    hold = on;
    state.mic.hold = on;
    state.mic.title = on ? HOLD_TIP : CLICK_TIP;
  }

  function micOff() {
    state.mic.on = false;
    state.mic.level = 0;
  }

  function startMic() {
    if (recording) return;
    recording = true;
    state.mic.on = true;
    asking = true;
    starting = tauri.core.invoke('mic_start').then(first => { asking = first === true; }, why => {
      asking = false;
      recording = false;
      state.mic.on = false;
      note(String(why));
    });
  }


  async function stopMic() {
    if (!recording) return;
    recording = false;
    await starting;
    asking = false;
    micOff();
    state.mic.wait = true;
    try {
      if (!await tauri.core.invoke('mic_stop')) state.mic.wait = false;
    } catch (why) {
      state.mic.wait = false;
      note(String(why));
    }
  }

  async function cancelMic() {
    if (!recording) return;
    recording = false;
    await starting;
    asking = false;
    micOff();
    tauri.core.invoke('mic_cancel').catch(console.error);
  }

  function heard(ev) {
    state.mic.wait = false;
    if (!ev.text) return note(ev.unheard || WORDS.unheard.silence);
    const before = state.text.trim();
    state.text = before ? `${state.text.trimEnd()} ${ev.text}` : ev.text;
    heardText = before ? null : ev.text;
    focusInput();
  }

  const mic = {
    down(e) {
      if (e.button !== 0 || !hold) return;
      e.preventDefault();
      e.currentTarget?.setPointerCapture?.(e.pointerId);
      startMic();
    },
    up() {
      if (hold) stopMic();
    },
    click() {
      if (hold) return;
      if (recording) stopMic();
      else startMic();
    },
    async menu(x, y) {
      closeMenu();
      const [m, devices] = await Promise.all([micSettings(), tauri.core.invoke('mic_devices').catch(() => [])]);
      const item = (text, tick, change) => ({text, tick, run: () => {
        closeMenu();
        const next = {...m, ...change};
        tauri.core.invoke('set_mic', {mic: next}).then(() => holdMode(next.hold), why => note(String(why), true));
      }});
      showMenu(x, y, [
        {label: 'Микрофон'},
        item('Как в системе', !m.device, {device: null}),
        ...devices.map(d => item(d, m.device === d, {device: d})),
        ...(m.device && !devices.includes(m.device) ? [item(`${m.device} - не подключён`, true, {device: m.device})] : []),
        {label: 'Язык'},
        item('Авто', m.language === 'auto', {language: 'auto'}),
        item('Русский', m.language === 'ru', {language: 'ru'}),
        {label: 'Запись'},
        item('Держать для записи', m.hold, {hold: !m.hold}),
      ]);
    },
  };

  micSettings().then(m => holdMode(m.hold));


  let unread = {count: 0, first: null};
  let seenSent = '';

  function showUnread(ev) {
    unread = {count: ev.count, first: ev.first ?? null};
    markSeen();
  }

  const rows = () => [...(feed.value?.querySelectorAll('[data-line]') ?? [])];

  function lastShown() {
    const bottom = feed.value.getBoundingClientRect().bottom;
    const list = rows();
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].getBoundingClientRect().top < bottom) return list[i].dataset.line;
    }
    return null;
  }

  const unreadRow = () => (unread.first ? rows().find(r => r.dataset.line === unread.first) ?? null : null);


  function markSeen() {
    if (!unread.count || document.hidden || !document.hasFocus() || !unreadRow()) return;
    const at = lastShown();
    if (!at || at === seenSent || new Date(at) < new Date(unread.first)) return;
    seenSent = at;
    send({type: 'seen', at}).then(ok => {
      if (!ok && seenSent === at) seenSent = '';
    });
  }


  async function openOnUnread() {
    const row = unread.count ? unreadRow() : null;
    if (!row) return;
    state.divider = row.dataset.line;
    await nextTick();
    const el = feed.value;
    const top = row.getBoundingClientRect().top - el.getBoundingClientRect().top;
    if (top >= 0 && top <= el.clientHeight - 24) return;
    pinned = false;
    el.scrollTop += el.querySelector('.s-unread').getBoundingClientRect().top - el.getBoundingClientRect().top - 8;
  }

  let lastActive = 0;
  function active() {
    if (!document.hasFocus() || Date.now() - lastActive < ACTIVE_EVERY) return;
    lastActive = Date.now();
    send({type: 'active'});
  }

  async function showSetup(on) {
    const s = state.setup;
    s.open = on;
    s.key = '';
    s.token = '';
    if (!on) return;
    s.error = '';
    s.manual = false;
    const c = await tauri.core.invoke('connection').catch(() => ({url: '', fingerprint: '', token: false}));
    s.url = c.url;
    s.print = c.fingerprint;
    s.tokenHint = c.token && c.url ? 'сохранён для этого сервера; новый - чтобы заменить' : 'из ключа связи';
  }

  function pair() {
    const s = state.setup;
    const manual = s.manual && !s.key.trim();
    const call = manual
      ? tauri.core.invoke('connect', {url: s.url, fingerprint: s.print, token: s.token})
      : tauri.core.invoke('pair', {key: s.key});
    call.then(() => showSetup(false), why => { s.error = String(why); });
  }

  function listen() {
    const on = (target, type, fn) => {
      target.addEventListener(type, fn);
      return () => target.removeEventListener(type, fn);
    };
    const subscribed = [
      tauri.event.listen('mic-level', e => { state.mic.level = e.payload; }),
      tauri.event.listen('mic-settings', e => holdMode(e.payload.hold)),
      tauri.event.listen('mic-ended', () => {
        recording = false;
        micOff();
        state.mic.wait = false;
        note('Запись дольше двух минут остановилась сама и не ушла. Скажи короче.');
      }),
    ];
    const offs = [
      () => subscribed.forEach(off => off.then(stop => stop())),
      () => [noteTimer, pausedTimer].forEach(clearTimeout),
      on(document, 'click', e => {
        closeMenu();
        if (state.keys && !e.target.closest('.s-vault.keys, .vault')) closeKeys();
      }),
      on(document, 'keydown', e => {
        if (e.key !== 'Escape') return;
        closeMenu();
        cancelMic();
        if (state.keys) closeKeys();
        else if (state.secret) cancelSecret();
        else if (state.goalMode) state.goalMode = false;
      }),
      on(window, 'focus', () => {
        active();
        openOnUnread();
        markSeen();
      }),
      on(window, 'blur', () => {
        state.divider = null;
        if (!asking) cancelMic();
      }),
      on(document, 'visibilitychange', () => {
        if (document.hidden) cancelMic();
        markSeen();
      }),
      on(window, 'dragover', e => e.preventDefault()),
      on(window, 'drop', e => {
        if (!e.dataTransfer.files.length) return;
        e.preventDefault();
        attachImage([...e.dataTransfer.files].find(f => f.type.startsWith('image/')) || e.dataTransfer.files[0]);
      }),
      ...['keydown', 'mousedown', 'wheel', 'focus'].map(name => on(window, name, active)),
    ];
    return () => offs.forEach(off => off());
  }

  return {
    key: KEY, state, feed, handle, send, note, follow, scrolled, toBottom, open, closeMenu, secretMenu, forgetSecret, retry, clip,
    goal, nextGoal, pauseGoal, goalMode, replyMenu, addMenu,
    nextAsk, choose, pick, dismiss, tune, submit, say, attachImage, detach, toggleKeys, pickKey, newConnection, sendSecret, secretFile, cancelSecret,
    mic, showSetup, pair, listen, persona: () => say('/persona'), toCabinet: () => tauri.core.invoke('open_cabinet').catch(console.error),
  };
}
