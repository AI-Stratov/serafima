import {computed, reactive} from 'vue';


export const DRAWING = {waiting: 'hunger1', bored: 'hunger2', impatient: 'hunger3', thinking: 'think', working: 'cooking', talking: 'talk', done: 'served', trouble: 'frown', tired: 'tired', asleep: 'sleep', dreaming: 'dream', urgent: 'reach', asking: 'ask', note: 'note'};

export const REACTION = {listening: ['listen', 2500], startled: ['poke', 1500], pleased: ['pleased', 3000], indignant: ['huff', 1800], noticed: ['hunger1', 2500],
  dizzy: ['dizzy', 5000], upturned: ['upturned', 5000], fell_forward: ['fellforward', 5000], fell_back: ['fellback', 5000],
  fell_left: ['fellleft', 5000], fell_right: ['fellright', 5000], calmed: ['calm', 3000]};
const REACT_SAY_MS = 2500;
const TROUBLE_SAY_MS = 15000;

const BADGE_AFTER_MS = 1500;

export function unreadWord(n) {
  const [ten, hundred] = [n % 10, n % 100];
  if (ten === 1 && hundred !== 11) return 'непрочитанное сообщение';
  if (ten >= 2 && ten <= 4 && (hundred < 12 || hundred > 14)) return 'непрочитанных сообщения';
  return 'непрочитанных сообщений';
}

export const sayFor = text => Math.min(30000, 4000 + text.length * 60);

export function createAvatar({connect, tauri}) {
  const state = reactive({pose: 'asleep', reacting: null, say: null, badge: 0});
  const drawing = computed(() => state.reacting || DRAWING[state.pose] || 'hunger1');
  let send = () => Promise.resolve(false);
  let offlineWhy = null;
  let sayTimer = null;
  let reactTimer = null;
  let badgeTimer = null;

  function bubble(text, ms, trouble = false) {
    clearTimeout(sayTimer);
    state.say = {text, trouble};
    if (ms) sayTimer = setTimeout(settle, ms);
  }

  function settle() {
    if (offlineWhy) state.say = {text: offlineWhy, trouble: true};
    else state.say = null;
  }

  function offline(why) {
    offlineWhy = why;
    state.pose = 'asleep';
    state.reacting = null;
    bubble(why, 0, true);
  }


  function react(ev) {
    const [drawn, ms] = REACTION[ev.reaction] || [];
    if (!drawn || (ev.reaction === 'listening' && ['asleep', 'dreaming', 'talking'].includes(state.pose))) return;
    clearTimeout(reactTimer);
    state.reacting = drawn;
    reactTimer = setTimeout(() => { state.reacting = null; }, ms);
    if (ev.text) bubble(ev.text, Math.max(ms, REACT_SAY_MS));
  }

  function unread(count) {
    clearTimeout(badgeTimer);
    if (!count) state.badge = 0;
    else if (state.badge) state.badge = count;
    else badgeTimer = setTimeout(() => { state.badge = count; }, BADGE_AFTER_MS);
  }

  function handle(ev) {
    switch (ev.type) {
      case 'hello':
        offlineWhy = null;
        settle();
        break;
      case 'state':
        if (ev.mood === 'trouble' && ev.note) bubble(ev.note, TROUBLE_SAY_MS, true);
        break;
      case 'face':
        state.pose = ev.pose;
        break;
      case 'react':
        react(ev);
        break;
      case 'say':
        bubble(ev.text, sayFor(ev.text));
        break;
      case 'unread':
        unread(ev.count);
        break;
    }
  }

  function open() {
    tauri.core.invoke('open_panel').catch(console.error);
  }

  const touch = kind => send({type: 'touch', touch: kind});

  function listen() {
    send = connect(handle, offline);
    return () => {
      [sayTimer, reactTimer, badgeTimer].forEach(clearTimeout);
    };
  }

  return {state, drawing, handle, open, touch, listen};
}
