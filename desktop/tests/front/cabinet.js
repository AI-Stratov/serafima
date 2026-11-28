import {createApp, nextTick} from 'vue';
import Cabinet from '../../front/src/cabinet/Cabinet.vue';

let mounted = [];

export async function cabinet({tauri: commands = {}, ok = true} = {}) {
  const sent = [];
  const listened = {};
  let onEvent;
  let onDown;
  const connect = (event, down) => {
    onEvent = event;
    onDown = down;
    return msg => {
      sent.push(JSON.parse(JSON.stringify(msg)));
      return Promise.resolve(ok);
    };
  };
  const tauri = {
    core: {invoke: (cmd, args) => (commands[cmd] ? commands[cmd](args) : Promise.resolve(null))},
    event: {listen: (name, handler) => { listened[name] = handler; return Promise.resolve(() => {}); }},
  };
  const host = document.createElement('div');
  host.style.height = '100vh';
  document.body.appendChild(host);
  const app = createApp(Cabinet, {connect, tauri});
  app.mount(host);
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
    sent,
    listened,
    settle,
    nav: () => [...root.querySelectorAll('.s-nav > button[data-section]')],
    main: () => root.querySelector('main'),
    text: () => root.querySelector('main').textContent,
    async handle(ev) {
      onEvent(ev);
      await settle();
    },
    async down(why) {
      onDown(why);
      await settle();
    },
    async open(id) {
      root.querySelector(`.s-nav button[data-section="${id}"]`).click();
      await settle();
    },
    async find(text) {
      const field = root.querySelector('.s-nav input[type="search"]');
      field.value = text;
      field.dispatchEvent(new Event('input'));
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

export async function type(input, value) {
  input.value = value;
  input.dispatchEvent(new Event(input.tagName === 'SELECT' ? 'change' : 'input'));
  await nextTick();
}

export async function submit(form) {
  form.dispatchEvent(new SubmitEvent('submit', {cancelable: true}));
  await nextTick();
  await new Promise(r => setTimeout(r, 0));
}
