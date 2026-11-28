import {test} from 'node:test';
import assert from 'node:assert/strict';
import {load, walk} from './dom.mjs';

const {renderMarkdown} = load('markdown.js');

const ALLOWED = new Set(['#text', 'P', 'BR', 'STRONG', 'CODE', 'PRE', 'A', 'UL', 'OL', 'LI', 'DIV', 'TABLE', 'TR', 'TH', 'TD']);

function render(text) {
  const out = renderMarkdown(text);
  const nodes = [...walk(out)];
  for (const n of nodes) {
    assert.ok(ALLOWED.has(n.tagName), `узел ${n.tagName} из ${JSON.stringify(text)}`);
    assert.deepEqual(n.attributes ?? {}, {}, `разметка или обработчик в ${n.tagName}`);
    if (n.tagName === 'A') {
      assert.equal(n.href, '#');
      assert.match(n.dataset.url, /^https?:\/\//);
    }
  }
  return {out, nodes, links: nodes.filter(n => n.tagName === 'A')};
}

test('javascript: в ссылке остаётся текстом', () => {
  for (const text of [
    '[нажми](javascript:alert(1))',
    '[нажми](JavaScript:alert(1))',
    '[нажми]( javascript:alert(1))',
    '[x](data:text/html,<script>alert(1)</script>)',
    'javascript:alert(1)',
  ]) {
    const {out, links} = render(text);
    assert.equal(links.length, 0, text);
    assert.equal(out.textContent, text);
  }
});

test('ссылка javascript: не оживает ни в жирном, ни в таблице, картинка остаётся текстом', () => {
  for (const text of [
    '**[x](javascript:alert(1))**',
    '| a |\n|---|\n| [x](javascript:alert(1)) |',
    '- **жми [x](javascript:alert(1))**',
  ]) {
    assert.equal(render(text).links.length, 0, text);
  }
  const {out, nodes, links} = render('![x](https://evil.example/x.png)');
  assert.ok(nodes.every(n => n.tagName !== 'IMG'));
  assert.deepEqual(links.map(a => a.dataset.url), ['https://evil.example/x.png']);
  assert.match(out.textContent, /^!x$/);
});

test('длинная строка без закрытой ссылки разбирается быстро', () => {
  for (const text of ['['.repeat(100000), '[a]('.repeat(25000), `[${'a'.repeat(100000)}`, `[a](https://${'x'.repeat(100000)}`]) {
    const started = performance.now();
    render(text);
    assert.ok(performance.now() - started < 500, `${text.slice(0, 8)}… ${text.length}`);
  }
});

test('теги из текста не становятся узлами', () => {
  for (const text of [
    '<script>alert(1)</script>',
    '`<script>alert(1)</script>`',
    '<img src=x onerror=alert(1)>',
    '**<b onclick=alert(1)>жирно</b>**',
    '```\n<script>alert(1)</script>\n```',
    '- <iframe src="https://evil.example"></iframe>',
    '# <svg onload=alert(1)>',
    '| <b>a</b> | <script>b</script> |\n|---|---|\n| <img onerror=x> | c |',
  ]) {
    assert.match(render(text).out.textContent, /<\w/, text);
  }
});

test('разметка в подписи ссылки остаётся текстом, адрес только http(s)', () => {
  const {links} = render('[<img src=x onerror=alert(1)>](https://example.com/a)');
  assert.equal(links.length, 1);
  assert.equal(links[0].textContent, '<img src=x onerror=alert(1)>');
  assert.equal(links[0].dataset.url, 'https://example.com/a');
  assert.ok(links[0].childNodes.length === 0);
});

test('продолжение после адреса не попадает в ссылку', () => {
  const {out, links} = render('[жми](https://a.example/x onmouseover=alert(1))');
  assert.deepEqual(links.map(a => a.dataset.url), ['https://a.example/x']);
  assert.match(out.textContent, /onmouseover=alert\(1\)\)$/);
  const bare = render('см. https://a.example/x"><img src=x onerror=alert(1)>').links;
  assert.deepEqual(bare.map(a => a.dataset.url), ['https://a.example/x']);
});

test('обычный текст и ссылки отрисовываются', () => {
  const {out, links} = render('Привет, **владелец**: `код` и [MR](https://git.example/mr/1), ещё http://pi.local:7878/x.');
  assert.deepEqual(links.map(a => a.dataset.url), ['https://git.example/mr/1', 'http://pi.local:7878/x']);
  assert.equal(out.childNodes[0].tagName, 'P');
});
