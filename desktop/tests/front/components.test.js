import {afterEach, expect, test} from 'vitest';
import {page} from 'vitest/browser';
import {createApp, h, nextTick} from 'vue';
import SQuestion from '../../front/src/components/SQuestion.vue';
import SButton from '../../front/src/components/SButton.vue';
import {problems} from './look.js';

let app;
let host;
afterEach(() => {
  app.unmount();
  host.remove();
});

async function question(props, buttons) {
  host = document.createElement('div');
  host.innerHTML = '<div class="s-window"><main class="s-main"></main></div>';
  document.body.appendChild(host);
  const next = [];
  app = createApp({render: () => h(SQuestion, {...props, onNext: () => next.push(1)}, buttons && (() => buttons.map(([label, primary]) => h(SButton, {primary}, () => label))))});
  app.mount(host.querySelector('main'));
  await nextTick();
  return {root: host.querySelector('.s-window'), ask: host.querySelector('.s-ask'), next};
}

test('варианты кнопками, первая основная, «ещё 2» показывает следующий вопрос', async () => {
  await page.viewport(320, 400);
  const q = await question({lead: 'Список собран: 37 писем можно убрать.', text: 'Что удалять?', options: ['Рассылки', 'Уведомления Jira', 'Приглашения'], more: 2});
  expect([...q.ask.querySelectorAll('.s-choices .label')].map(k => k.textContent)).toEqual(['Рассылки', 'Уведомления Jira', 'Приглашения']);
  expect([...q.ask.querySelectorAll('.s-choices .primary')]).toHaveLength(1);
  expect(q.ask.querySelector('b').textContent).toBe('Список собран: 37 писем можно убрать.');
  const more = q.ask.querySelector('.s-btn.link');
  expect(more.textContent.trim()).toBe('ещё 2');
  more.click();
  expect(q.next).toEqual([1]);
  expect(problems(q.root)).toEqual([]);
});

test('вопрос-граница: последствие слева, «Нет» и «Да» справа, высота 32, без наложений в 320', async () => {
  await page.viewport(320, 400);
  const q = await question({lead: 'Исправление готово: таймаут в тесте auth_refresh.', text: 'Открыть MR?', why: 'MR откроется от твоего имени'}, [['Нет', false], ['Да', true]]);
  const row = q.ask.querySelector('.s-buttons');
  expect([...row.children].map(c => c.textContent.trim())).toEqual(['MR откроется от твоего имени', 'Нет', 'Да']);
  expect(row.querySelector('.primary').textContent.trim()).toBe('Да');
  expect(problems(q.root)).toEqual([]);
});
