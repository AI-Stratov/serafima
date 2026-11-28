import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readdirSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const WORD = '[^\'"`\\n]*[А-Яа-яЁё][^\'"`\\n]*';
const COMPARED = [
  new RegExp(`[=!]==?\\s*(['"\`])${WORD}\\1`),
  new RegExp(`(['"\`])${WORD}\\1\\s*[=!]==?`),
  new RegExp(`\\.(includes|startsWith|endsWith)\\((['"\`])${WORD}\\2\\)`),
  new RegExp(`case\\s+(['"\`])${WORD}\\1\\s*:`),
];

test('в интерфейсе нет сравнений с русскими строками', () => {
  const root = fileURLToPath(new URL('../../', import.meta.url));
  const files = ['ui', 'front/src'].flatMap(dir => readdirSync(join(root, dir), {recursive: true}).map(f => join(dir, f)));
  const found = [];
  for (const file of files.filter(f => /\.(js|vue)$/.test(f))) {
    readFileSync(join(root, file), 'utf8').split('\n').forEach((text, i) => {
      if (COMPARED.some(re => re.test(text))) found.push(`${file}:${i + 1}: ${text.trim()}`);
    });
  }
  assert.deepEqual(found, []);
});
