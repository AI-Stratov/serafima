import {createApp, nextTick} from 'vue';
import Panel from '../../front/src/panel/Panel.vue';

const scripts = Promise.all(['/markdown.js', '/pictures.js'].map(src => new Promise((done, failed) => {
  const s = Object.assign(document.createElement('script'), {src});
  s.onload = done;
  s.onerror = failed;
  document.head.appendChild(s);
})));

let mounted = [];

export async function panel({tauri: commands = {}, send: answer = () => Promise.resolve(true)} = {}) {
  await scripts;
  const sent = [];
  const called = [];
  const listened = {};
  const unlistened = [];
  let onEvent;
  let onDown;
  let onSetup;
  const connect = (event, down, setup) => {
    onEvent = event;
    onDown = down;
    onSetup = setup;
    return msg => {
      sent.push(JSON.parse(JSON.stringify(msg)));
      return answer(msg);
    };
  };
  const tauri = {
    core: {
      invoke: (cmd, args) => {
        called.push(cmd);
        if (commands[cmd]) return commands[cmd](args);
        if (cmd === 'mic_settings') return Promise.resolve({device: null, language: 'auto', hold: true});
        return Promise.resolve(null);
      },
    },
    event: {listen: (name, handler) => { listened[name] = handler; return Promise.resolve(() => unlistened.push(name)); }},
  };
  const host = document.createElement('div');
  host.style.height = '100vh';
  document.body.appendChild(host);
  const app = createApp(Panel, {connect, tauri, markdown: window.renderMarkdown, pictureStore: window.pictureStore});
  const vm = app.mount(host);
  mounted.push({app, host});
  const root = host.firstElementChild;
  const settle = async () => {
    for (let i = 0; i < 3; i++) {
      await nextTick();
      await new Promise(r => setTimeout(r, 0));
    }
  };
  return {
    root,
    state: vm.state,
    sent,
    called,
    listened,
    unlistened,
    settle,
    unmount: () => {
      const i = mounted.findIndex(m => m.host === host);
      mounted[i].app.unmount();
      host.remove();
      mounted.splice(i, 1);
    },
    feed: () => root.querySelector('main'),
    $: selector => root.querySelector(selector),
    all: selector => [...root.querySelectorAll(selector)],
    async handle(...events) {
      for (const ev of events) onEvent(ev);
      await settle();
    },
    async down(why) {
      onDown(why);
      await settle();
    },
    async setup(on) {
      onSetup(on);
      await settle();
    },
  };
}

export function unmountAll() {
  for (const {app, host} of mounted) {
    app.unmount();
    host.remove();
  }
  mounted = [];
}

export const hello = (hears = true) => ({type: 'hello', version: 2, persona: {id: 'serafima', name: 'Серафима'}, hears});
