import {writeFileSync, readFileSync, existsSync, mkdirSync} from 'node:fs';
import {basename, dirname, relative, resolve} from 'node:path';

function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--profile' || arg === '--out') {
      const value = argv[i + 1];
      if (!value) {
        throw new Error(`${arg} requires a value`);
      }
      args[arg.slice(2)] = value;
      i += 1;
    } else if (arg === '--sources') {
      const value = argv[i + 1] ?? '';
      args.sources = value.split(',').map(item => item.trim()).filter(Boolean);
      i += 1;
    } else {
      throw new Error(`unknown argument ${arg}`);
    }
  }
  if (!args.profile || !args.out) {
    throw new Error('usage: build-ui-registry.mjs --profile <file> --sources <files> --out <file>');
  }
  return args;
}

function fail(message) {
  console.error(`build-ui-registry: ${message}`);
  process.exitCode = 1;
}

function nativeRequirement(source) {
  let directory = dirname(resolve(source));
  while (true) {
    const file = resolve(directory, 'package.json');
    if (existsSync(file)) {
      const metadata = JSON.parse(readFileSync(file, 'utf8'));
      const requirement = metadata.serafima_ui;
      if (requirement === undefined) return null;
      if (typeof metadata.name !== 'string' || !metadata.name || !requirement || typeof requirement !== 'object' || Array.isArray(requirement)
        || Object.keys(requirement).sort().join(',') !== 'native_min_version,remote_manifest_schema'
        || typeof requirement.native_min_version !== 'string' || !/^\d+\.\d+\.\d+$/.test(requirement.native_min_version)
        || requirement.remote_manifest_schema !== 'serafima.remote-product/2') throw new Error('invalid package Native compatibility metadata');
      return {package: metadata.name, ...requirement};
    }
    const parent = dirname(directory);
    if (parent === directory) return null;
    directory = parent;
  }
}

function main() {
  let args;
  try {
    args = parseArgs(process.argv);
  } catch (error) {
    fail(error.message);
    return;
  }
  let profile;
  try {
    profile = JSON.parse(readFileSync(args.profile, 'utf8'));
  } catch (error) {
    fail(`cannot read profile: ${error.message}`);
    return;
  }
  const out = resolve(args.out);
  const entries = args.sources.map(source => ({source, module: withDot(relative(dirname(out), resolve(source))).replaceAll('\\', '/').replace(/\.ts$/, '')}));
  entries.sort((a, b) => (a.module < b.module ? -1 : a.module > b.module ? 1 : 0));
  const seen = new Set();
  for (const entry of entries) {
    let name = importName(entry.module);
    if (name === 'module_index') {
      name = importName(entry.module.split('/').slice(-3, -2).join('/'));
    }
    while (seen.has(name)) {
      name = `${name}_x`;
    }
    seen.add(name);
    entry.name = name;
  }
  const instanceIds = (profile.client_instances ?? []).map(instance => instance.instance_id).sort();
  const profileId = basename(args.profile).replace(/\.json$/, '');
  const requirements = entries.map(entry => nativeRequirement(entry.source)).filter(Boolean).sort((left, right) => left.package < right.package ? -1 : left.package > right.package ? 1 : 0);
  const lines = [
    "import type {UiModuleDefinition} from '@serafima/ui-sdk';",
    ...entries.flatMap(entry => [`import * as ${entry.name} from '${entry.module}';`]),
    '',
    'export const GENERATED_MODULES: ReadonlyArray<UiModuleDefinition> = [',
    ...entries.map(entry => `  ${entry.name}.default as UiModuleDefinition,`),
    '];',
    '',
    `export const PROFILE_INSTANCE_IDS: readonly string[] = ${JSON.stringify(instanceIds)};`,
    '',
    `export const PROFILE_ID: string = ${JSON.stringify(profileId)};`,
    '',
    `export const GENERATED_NATIVE_REQUIREMENTS = ${JSON.stringify(requirements)} as const;`,
    '',
  ];
  if (existsSync(out) && readFileSync(out, 'utf8') === lines.join('\n')) {
    return;
  }
  mkdirSync(dirname(out), {recursive: true});
  writeFileSync(out, lines.join('\n'));
}

function withDot(path) {
  return path.startsWith('.') ? path : `./${path}`;
}

function importName(moduleId) {
  const base = moduleId.split('/').pop().replaceAll('-', '_').replaceAll('.', '_');
  return `module_${base}`;
}

main();
