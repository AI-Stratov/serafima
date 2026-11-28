import {test} from 'node:test';
import assert from 'node:assert/strict';
import {fakeTauri, load} from './dom.mjs';

test('подписки на события соединения - только для своего окна', () => {
  const tauri = fakeTauri('cabinet');
  load('link.js', {__TAURI__: tauri.api}).connectServer(() => {}, () => {}, () => {});
  assert.deepEqual(tauri.listened.map(l => l.name), ['server', 'down', 'setup']);
  for (const l of tauri.listened) assert.equal(JSON.stringify(l.options), '{"target":"cabinet"}');
});
