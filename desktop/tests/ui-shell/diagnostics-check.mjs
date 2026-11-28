import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {cp, mkdir, mkdtemp, readFile, readdir, realpath, symlink, unlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {basename, dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

const desktop = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const requested = process.env['UI_BROWSER_EVIDENCE_DIR'] ?? await mkdtemp(join(tmpdir(), 'serafima-ui-diagnostics-'));
await mkdir(requested, {recursive: true});
const evidence = await realpath(resolve(requested));
const passedDirectory = await mkdtemp(join(evidence, 'passed-'));
const failedDirectory = await mkdtemp(join(evidence, 'failed-'));
const config = join(desktop, 'vitest.ui.browser.config.ts');
const vitest = join(desktop, 'node_modules/vitest/vitest.mjs');
const report = {status: 'failed', evidence, passedDirectory, failedDirectory};
try {
  const passed = await run(['run', 'tests/ui-shell/design.browser.test.ts', '-t', '^public button forwards activate$', '--config', config, '--reporter=verbose'], passedDirectory);
  assert.equal(passed.code, 0, passed.output);
  assert(passed.output.includes('1 passed'));
  assert(!passed.output.includes('Access denied'));
  assert.equal((await traceFiles(passedDirectory)).filter(path => path.endsWith('.trace.zip')).length, 0);
  report.successfulTestWithExternalTrace = true;

  const fixture = join(failedDirectory, `diagnostic-${basename(failedDirectory)}.browser.test.ts`);
  const marker = 'diagnostic-failure-canary';
  await writeFile(fixture, `import {expect,test} from 'vitest';\ntest('diagnostic failure canary',async()=>{document.body.innerHTML='<section>${marker}</section>';await fetch('/diagnostic-canary-request');expect('intentional capture failure').toBe('expected canary failure');});\n`);
  const fixtureConfig = join(failedDirectory, 'canary.config.mjs');
  await writeFile(fixtureConfig, `import config from ${JSON.stringify(config)};\nconfig.test.include=[${JSON.stringify(fixture)}];\nexport default config;\n`);
  await symlink(join(desktop, 'node_modules'), join(failedDirectory, 'node_modules'));
  let failed;
  try {
    failed = await run(['run', '--config', fixtureConfig, '--reporter=verbose'], failedDirectory);
  } finally {
    await unlink(join(failedDirectory, 'node_modules'));
  }
  assert.equal(failed.code, 1, failed.output);
  assert(failed.output.includes('intentional capture failure'));
  assert(!failed.output.includes('Access denied'));
  const traces = await traceFiles(failedDirectory);
  const archive = traces.find(path => path.endsWith('.trace.zip'));
  assert(archive, failed.output);
  let snapshots = '';
  for (const path of traces.filter(path => path.endsWith('.trace') || path.endsWith('.network'))) snapshots += await readFile(path, 'utf8');
  assert(snapshots.includes('frame-snapshot') && snapshots.includes(marker));
  assert(snapshots.includes('diagnostic-canary-request'));
  const screenshotDirectory = join(desktop, '.vitest/attachments/failure-screenshots', basename(fixture));
  const screenshot = (await readdir(screenshotDirectory)).find(name => name.endsWith('.png'));
  assert(screenshot, failed.output);
  const image = await readFile(join(screenshotDirectory, screenshot));
  assert.equal(image.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  await cp(join(screenshotDirectory, screenshot), join(failedDirectory, 'failure.png'));
  report.intentionalFailure = {exitCode: failed.code, screenshot: join(failedDirectory, 'failure.png'), trace: archive, domSnapshot: true, networkRequest: true};
  report.status = 'passed';
} catch (error) {
  report.error = String(error?.stack ?? error);
  process.exitCode = 1;
} finally {
  await writeFile(join(evidence, 'report.json'), `${JSON.stringify(report, null, 2)}\n`);
  console.log(`diagnostics-check ${report.status}: ${evidence}`);
}

async function run(args, directory) {
  const child = spawn(process.execPath, [vitest, ...args], {
    cwd: desktop,
    env: {...process.env, PLAYWRIGHT_BROWSERS_PATH: '0', UI_BROWSER_EVIDENCE_DIR: directory},
    detached: true,
  });
  let output = '';
  child.stdout.on('data', value => {output += value;});
  child.stderr.on('data', value => {output += value;});
  let timedOut = false;
  let force;
  const timer = setTimeout(() => {
    timedOut = true;
    try {process.kill(-child.pid, 'SIGTERM');} catch {}
    force = setTimeout(() => {try {process.kill(-child.pid, 'SIGKILL');} catch {}}, 5000);
  }, 45000);
  try {
    const code = await new Promise((done, reject) => {
      child.on('error', reject);
      child.on('close', code => done(code));
    });
    await writeFile(join(directory, 'vitest.log'), output);
    await writeFile(join(directory, 'result.json'), `${JSON.stringify({code, timedOut, args, pid: child.pid}, null, 2)}\n`);
    assert.equal(timedOut, false, output);
    return {code, output};
  } finally {
    clearTimeout(timer);
    clearTimeout(force);
  }
}

async function traceFiles(directory) {
  const traces = join(directory, 'traces');
  return (await readdir(traces)).map(name => join(traces, name));
}
