import {afterEach, expect, test} from 'vitest';
import {page} from 'vitest/browser';
import {problems, ready} from './look.js';

let host;
afterEach(() => host.remove());

async function shown(html) {
  await page.viewport(560, 400);
  host = document.createElement('div');
  host.innerHTML = `<div class="s-window" style="height:400px"><main class="s-main">${html}</main></div>`;
  document.body.appendChild(host);
  await ready();
  return host.firstElementChild;
}

test('чистая раскладка - без замечаний', async () => {
  const root = await shown('<div class="s-buttons"><button class="s-btn">Нет</button><button class="s-btn primary">Да</button></div>');
  expect(problems(root)).toEqual([]);
});

test('наложенные кнопки замечены', async () => {
  const root = await shown('<div style="position:relative;height:40px"><button class="s-btn" style="position:absolute;left:0">Нет</button><button class="s-btn" style="position:absolute;left:10px">Да</button></div>');
  expect(problems(root).join('\n')).toMatch(/наложились: button\.s-btn «Нет» и button\.s-btn «Да»/);
});

test('вылезающее за край замечено', async () => {
  const root = await shown('<b style="display:inline-block;width:2000px">Очень широкая строка</b>');
  const found = problems(root).join('\n');
  expect(found).toMatch(/содержимое шире окна/);
  expect(found).toMatch(/за краем: b\. «Очень широкая строка»/);
});

test('кнопки одного ряда разной высоты и чужая высота замечены', async () => {
  const root = await shown('<div class="s-buttons"><button class="s-btn">Нет</button><button class="s-btn icon">✕</button><button class="s-btn" style="height:36px">Да</button></div>');
  const found = problems(root).join('\n');
  expect(found).toMatch(/в одном ряду разной высоты: button\.s-btn «Нет» и button\.s-btn\.icon «✕»/);
  expect(found).toMatch(/кнопка высотой 36: button\.s-btn «Да»/);
});

test('кнопка под чужим слоем замечена', async () => {
  const root = await shown('<div style="position:relative"><button class="s-btn">Найти</button><div style="position:absolute;inset:0"></div></div>');
  expect(problems(root).join('\n')).toMatch(/не нажать, сверху div\. «»: button\.s-btn «Найти»/);
});

test('текст, сжатый в ноль, замечен', async () => {
  const root = await shown('<div style="display:flex;width:120px"><b style="flex:none;white-space:nowrap">Очень длинное имя окна</b><span style="min-width:0;overflow:hidden">нет связи</span></div>');
  expect(problems(root).join('\n')).toMatch(/сжато в ноль: span\. «нет связи»/);
});

test('под всплывающим слоем ничего не проверяется, а сам слой проверяется', async () => {
  const pop = '<div class="s-pop" style="position:absolute;inset:0 auto auto 0;width:200px;max-height:none"><button class="s-btn">Один</button><button class="s-btn" style="margin-top:-20px">Два</button></div>';
  const root = await shown(`<div style="position:relative"><button class="s-btn">Найти</button>${pop}</div>`);
  const found = problems(root).join('\n');
  expect(found).not.toMatch(/«Найти»/);
  expect(found).toMatch(/наложились: button\.s-btn «Один» и button\.s-btn «Два»/);
});
