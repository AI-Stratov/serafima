import {mkdtempSync, existsSync, readFileSync, statSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {expect, test} from 'vitest';
import {runComposition} from './runner';

const SHELL = '<!doctype html><html><head><title>broken</title></head><body><div id="app"></div></body></html>';

test('failed boot keeps console log, dom snapshot and screenshot in evidence', async () => {
  const root = mkdtempSync(join(tmpdir(), 's7-failure-'));
  try {
    const dist = join(root, 'dist');
    const evidence = join(root, 'evidence');
    const {mkdirSync} = await import('node:fs');
    mkdirSync(dist, {recursive: true});
    const {writeFileSync} = await import('node:fs');
    writeFileSync(join(dist, 'shell.html'), SHELL, 'utf8');

    const outcome = await runComposition({distDir: dist, composition: 'failure-case', evidenceDir: evidence, timeoutMs: 2000});

    expect(outcome.bootOk, 'boot ok').toBe(false);
    expect(outcome.bootError, 'boot error').toBeTruthy();

    const consoleLog = join(evidence, 'failure-case.console.log');
    const dom = join(evidence, 'failure-case.dom.html');
    const png = join(evidence, 'failure-case.png');
    expect(existsSync(consoleLog), 'console.log').toBe(true);
    expect(existsSync(dom), 'dom.html').toBe(true);
    expect(readFileSync(dom, 'utf8')).toContain('<div id="app">');
    expect(existsSync(png), 'png').toBe(true);
    expect(statSync(png).size, 'png bytes').toBeGreaterThan(0);
  } finally {
    rmSync(root, {recursive: true, force: true});
  }
});
