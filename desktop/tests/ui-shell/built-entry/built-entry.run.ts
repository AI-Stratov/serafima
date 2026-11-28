import {createHash} from 'node:crypto';
import {readdirSync, readFileSync, statSync, writeFileSync} from 'node:fs';
import {join, sep} from 'node:path';
import {afterAll, expect, test} from 'vitest';
import {runComposition, type BootOutcome} from './runner';

const distRoot = process.env['BUILT_ENTRY_DIST_ROOT'];
if (!distRoot) {
  throw new Error('BUILT_ENTRY_DIST_ROOT не задан: путь к рабочему каталогу A10 с ui-base/ui-text-sc/alternate-root dist');
}
const workDir = process.env['BUILT_ENTRY_WORK_DIR'] ?? '/tmp/ui-repair2-1104/a';
const distDir = (composition: string) => join(distRoot, composition, 'dist');

const sha256 = (data: Uint8Array) => createHash('sha256').update(data).digest('hex');

function distInputs(composition: string): Record<string, string> {
  const inputs: Record<string, string> = {};
  const root = distDir(composition);
  for (const entry of readdirSync(root, {recursive: true}) as string[]) {
    const path = join(root, entry);
    if (statSync(path).isFile()) {
      inputs[entry.split(sep).join('/')] = sha256(readFileSync(path));
    }
  }
  return inputs;
}

const outcomes: Record<string, BootOutcome> = {};
const run = async (composition: string, openAssistant = false): Promise<BootOutcome> => {
  outcomes[composition] ??= await runComposition({distDir: distDir(composition), composition, openAssistant, evidenceDir: workDir});
  return outcomes[composition];
};

test('built ui-base dist boots without assistant and mounts the layout root', async () => {
  const outcome = await run('ui-base');
  expect(outcome.bootError, 'boot error').toBeNull();
  expect(outcome.bootOk, 'boot ok').toBe(true);
  expect(outcome.root).toEqual({owner: 'client:layout_a', localId: 'main'});
});

test('built ui-text-sc dist boots with the assistant instance present', async () => {
  const outcome = await run('ui-text-sc', true);
  expect(outcome.bootError, 'boot error').toBeNull();
  expect(outcome.bootOk, 'boot ok').toBe(true);
  expect(outcome.assistantInstances).toEqual([{instance_id: 'assistant_a', surface: 'assistant_panel', mounted: true}]);
});

test('built alternate-root dist mounts a different visible root', async () => {
  const base = await run('ui-base');
  const outcome = await run('alternate-root');
  expect(outcome.bootError, 'boot error').toBeNull();
  expect(outcome.bootOk, 'boot ok').toBe(true);
  expect(outcome.root).toEqual({owner: 'client:fixture_a', localId: 'progress_surface'});
  expect(outcome.root).not.toEqual(base.root);
});

afterAll(() => {
  const evidence: string[] = [];
  for (const composition of ['ui-base', 'ui-text-sc', 'alternate-root']) {
    evidence.push(join(workDir, `${composition}.console.log`));
  }
  const runs: Record<string, unknown> = {
    'ui-base': outcomes['ui-base']
      ? {boot_ok: outcomes['ui-base'].bootOk, boot_error: outcomes['ui-base'].bootError, root_owner: outcomes['ui-base'].root?.owner ?? null, root_local_id: outcomes['ui-base'].root?.localId ?? null}
      : {boot_ok: false, boot_error: 'run not completed', root_owner: null, root_local_id: null},
    'ui-text-sc': outcomes['ui-text-sc']
      ? {boot_ok: outcomes['ui-text-sc'].bootOk, boot_error: outcomes['ui-text-sc'].bootError, assistant_instances: outcomes['ui-text-sc'].assistantInstances}
      : {boot_ok: false, boot_error: 'run not completed', assistant_instances: []},
    'alternate-root': outcomes['alternate-root']
      ? {
          boot_ok: outcomes['alternate-root'].bootOk,
          boot_error: outcomes['alternate-root'].bootError,
          root_owner: outcomes['alternate-root'].root?.owner ?? null,
          root_local_id: outcomes['alternate-root'].root?.localId ?? null,
          differs_from_base:
            Boolean(outcomes['ui-base']?.root) && Boolean(outcomes['alternate-root'].root)
            && (outcomes['alternate-root']?.root?.owner !== outcomes['ui-base']?.root?.owner || outcomes['alternate-root']?.root?.localId !== outcomes['ui-base']?.root?.localId),
        }
      : {boot_ok: false, boot_error: 'run not completed', root_owner: null, root_local_id: null, differs_from_base: false},
  };
  const report = {
    schema: 'built-entry-report/1',
    runs,
    dist_inputs: Object.fromEntries(['ui-base', 'ui-text-sc', 'alternate-root'].map(composition => [composition, distInputs(composition)])),
    evidence,
  };
  writeFileSync(join(workDir, 'built-entry-report.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');
});
