import {test} from 'node:test';
import assert from 'node:assert/strict';
import {load} from './dom.mjs';

const {pictureStore} = load('pictures.js');

test('картинки, ушедшие из ленты, забываются', () => {
  const p = pictureStore();
  for (const name of ['a', 'b', 'c']) {
    p.ask(name);
    assert.ok(p.put(name, `data:image/png;base64,${name}`));
  }
  p.keep(new Set(['c']));
  assert.equal(p.get('a'), undefined);
  assert.equal(p.get('b'), undefined);
  assert.equal(p.get('c'), 'data:image/png;base64,c');
});

test('ответ на запрос, который уже не нужен, не сохраняется', () => {
  const p = pictureStore();
  p.ask('a');
  p.keep(new Set());
  assert.equal(p.put('a', 'data:image/png;base64,a'), false);
  assert.equal(p.get('a'), undefined);
  assert.equal(p.put('never', 'data:image/png;base64,x'), false);
  assert.equal(p.get('never'), undefined);
});

test('после переподключения запросы без ответа забываются, полученное остаётся', () => {
  const p = pictureStore();
  p.ask('waiting');
  p.ask('shown');
  p.put('shown', 'data:image/png;base64,s');
  p.ask('removed');
  p.put('removed', '');
  p.unask();
  assert.equal(p.get('waiting'), undefined);
  assert.equal(p.get('shown'), 'data:image/png;base64,s');
  assert.equal(p.get('removed'), '');
});
