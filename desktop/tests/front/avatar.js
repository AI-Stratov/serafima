import {createApp, nextTick} from 'vue';
import Avatar from '../../front/src/avatar/Avatar.vue';

const loaded = Promise.all([
  new Promise((done, failed) => document.head.appendChild(Object.assign(document.createElement('script'), {src: '/sima.js', onload: done, onerror: failed}))),
  new Promise((done, failed) => document.head.appendChild(Object.assign(document.createElement('link'), {rel: 'stylesheet', href: '/sima.css', onload: done, onerror: failed}))),
]);

let mounted = [];

export async function avatar({dark = false} = {}) {
  await loaded;
  const sent = [];
  const called = [];
  let onEvent;
  let onDown;
  const connect = (event, down) => {
    onEvent = event;
    onDown = down;
    return msg => {
      sent.push(msg);
      return Promise.resolve(true);
    };
  };
  const tauri = {
    core: {
      invoke: (cmd, args) => {
        called.push([cmd, args]);
        return Promise.resolve(null);
      },
    },
    window: {getCurrentWindow: () => ({startDragging: () => called.push(['drag'])})},
  };
  const host = document.createElement('div');
  host.className = dark ? 's-wallpaper dark' : 's-wallpaper';
  host.style.cssText = 'height:100vh;display:flex;flex-direction:column;justify-content:flex-end';
  document.body.appendChild(host);
  const app = createApp(Avatar, {connect, tauri, draw: simaSvg});
  const vm = app.mount(host);
  mounted.push({app, host});
  const settle = async () => {
    for (let i = 0; i < 3; i++) {
      await nextTick();
      await Promise.resolve();
    }
  };
  await settle();
  return {
    host,
    root: host.firstElementChild,
    state: vm.state,
    sent,
    touches: () => sent.filter(m => m.type === 'touch').map(m => m.touch),
    called: name => called.filter(([cmd]) => cmd === name).map(([, args]) => args),
    settle,
    drawn: () => host.querySelector('.pose svg').getAttribute('class').replace('p-', ''),
    $: selector => host.querySelector(selector),
    async handle(...events) {
      for (const ev of events) onEvent(ev);
      await settle();
    },
    async down(why) {
      onDown(why);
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
