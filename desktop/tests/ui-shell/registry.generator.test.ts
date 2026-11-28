import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {describe, expect, it} from 'vitest';

const script = resolve(import.meta.dirname, '../../scripts/build-ui-registry.mjs');
const profile = {version: 1, client_instances: [], windows: [], roles: [], selections: []};

function run(profileValue: unknown, sources: string[], out: string): string {
  const dir = mkdtempSync(join(tmpdir(), 'ui-registry-'));
  const profilePath = join(dir, 'profile.json');
  writeFileSync(profilePath, JSON.stringify(profileValue));
  try {
    execFileSync('node', [script, '--profile', profilePath, '--sources', sources.join(','), '--out', out], {cwd: resolve(import.meta.dirname, '../..')});
    return readFileSync(out, 'utf8');
  } finally {
    rmSync(dir, {recursive: true, force: true});
  }
}

describe('build-ui-registry', () => {
  it('produces byte-identical output for repeated runs', () => {
    const first = run(profile, [], join(tmpdir(), 'ui-registry-out-1.ts'));
    const second = run(profile, [], join(tmpdir(), 'ui-registry-out-2.ts'));
    expect(first).toBe(second);
  });

  it('emits imports sorted by module id', () => {
    const out = run(profile, ['front/src/shell/registry.ts', 'front/src/shell/boot.ts'], join(tmpdir(), 'ui-registry-out-3.ts'));
    expect(out).toContain('import * as module_boot from ');
    expect(out).toContain('import * as module_registry from ');
    expect(out.indexOf('module_boot')).toBeLessThan(out.indexOf('module_registry'));
  });

  it('serializes profile instance ids', () => {
    const out = run({...profile, client_instances: [{instance_id: 'b'}, {instance_id: 'a'}]}, [], join(tmpdir(), 'ui-registry-out-4.ts'));
    expect(out).toContain('["a","b"]');
  });

  it('reads Native requirements from the actual selected package and rejects malformed declarations', () => {
    const dir = mkdtempSync(join(tmpdir(), 'ui-cohort-registry-'));
    try {
      const dist = join(dir, 'dist'); mkdirSync(dist);
      const source = join(dist, 'index.js'); writeFileSync(source, 'export default {};');
      const out = join(dir, 'registry.ts');
      const metadata = {name:'@vendor/example',version:'2.3.4',serafima_ui:{native_min_version:'0.1.1',remote_manifest_schema:'serafima.remote-product/2'}};
      writeFileSync(join(dir, 'package.json'), JSON.stringify(metadata));
      const generated = run(profile, [source], out);
      expect(generated).toContain('export const GENERATED_NATIVE_REQUIREMENTS = [{"package":"@vendor/example","native_min_version":"0.1.1","remote_manifest_schema":"serafima.remote-product/2"}] as const;');
      metadata.serafima_ui.native_min_version = '0.1.2';
      writeFileSync(join(dir, 'package.json'), JSON.stringify(metadata));
      expect(run(profile,[source],out)).toContain('"native_min_version":"0.1.2"');
      writeFileSync(join(dir, 'package.json'), JSON.stringify({...metadata,serafima_ui:{...metadata.serafima_ui,hidden_alias:'legacy'}}));
      expect(()=>run(profile,[source],out)).toThrow();
      expect(readFileSync(source,'utf8')).toBe('export default {};');
    } finally {rmSync(dir,{recursive:true});}
  });
});
