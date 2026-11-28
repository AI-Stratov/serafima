import {spawn, type ChildProcessByStdio} from 'node:child_process';
import type {Readable, Writable} from 'node:stream';
import {existsSync, mkdirSync, mkdtempSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:net';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const here = (rel: string) => fileURLToPath(new URL(rel, import.meta.url));
const desktop = here('../..');

const FINGERPRINT = 'EC:9D:A8:02:F0:12:64:52:EE:29:AC:66:C7:2D:77:BD:08:BC:D0:92:F2:91:48:C9:B1:41:F7:96:F8:61:9E:81';
const BASE_STACK_SCRIPT = process.env['SERAFIMA_UI_BASE_STACK'] ?? '';
const TEXT_STACK_SCRIPT = process.env['SERAFIMA_UI_TEXT_STACK'] ?? '';


function stackScript(): string {
  return process.env['SERAFIMA_UI_STACK_SCRIPT'] === 'text' ? TEXT_STACK_SCRIPT : BASE_STACK_SCRIPT;
}
const CERT = here('../../../product/tests/fixtures/text_preflight.crt');
const BEARER = 'ui-test-bearer';
const SERVER_ID = 'ui-gw-local';
const BINARY = path.join(desktop, 'tests/ui-driver-harness/target/debug/examples/ui_bridge_probe');

export interface ProbeResponse {
  ok: boolean;
  result?: unknown;
  error?: {code: string; message: string};
}

type ProbeProcess = ChildProcessByStdio<Writable, Readable, Readable>;

type StackProcess = ChildProcessByStdio<null, Readable, Readable>;

interface NativeState {
  stack: StackProcess;
  probe: ProbeProcess;
  workDir: string;
  port: number;
}

let state: NativeState | null = null;
let starting: Promise<NativeState> | null = null;
let queue: Promise<unknown> = Promise.resolve();

const freePort = async (): Promise<number> =>
  new Promise(resolve => {
    const server = createServer();
    server.listen(0, '127.0.0.1', () => {
      const port = (server.address() as {port: number}).port;
      server.close(() => resolve(port));
    });
  });

async function start(): Promise<NativeState> {
  const port = await freePort();
  const workDir = path.join(os.tmpdir(), `ui${process.env['SERAFIMA_UI_STACK_SCRIPT'] === 'text' ? '7' : '6'}-native-stack-${port}`);
  mkdirSync(workDir, {recursive: true});
  if (!existsSync(BINARY)) {
    throw new Error('probe binary отсутствует: cargo build --example ui_bridge_probe в tests/ui-driver-harness');
  }

  const stackEnv = process.env['SERAFIMA_UI_STACK_SCRIPT'] === 'text'
    ? {...process.env, SERAFIMA_UI_BEARER: BEARER, SERAFIMA_TEXT_BEARER: BEARER}
    : {...process.env, SERAFIMA_UI_BEARER: BEARER};
  const stack = spawn('bash', [stackScript(), String(port), workDir], {
    env: stackEnv,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  stack.stdout.on('data', () => {});
  stack.stderr.on('data', (chunk: Buffer) => process.stderr.write(`[ui-stack] ${chunk}`));
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('стек не поднялся за 90s')), 90_000);
    const ready = setInterval(() => {
      const socket = createServer();
      void socket;
      import('node:net').then(({connect}) => {
        const probe = connect({host: '127.0.0.1', port}, () => {
          probe.destroy();
          clearTimeout(timer);
          clearInterval(ready);
          resolve();
        });
        probe.on('error', () => probe.destroy());
      });
    }, 500);
  });

  const probeState = path.join(workDir, 'probe-state');
  const probeData = path.join(workDir, 'probe-data');
  mkdirSync(probeState, {recursive: true});
  mkdirSync(probeData, {recursive: true});
  writeFileSync(path.join(probeState, 'token.txt'), BEARER);
  const configPath = path.join(workDir, 'ui-config.json');
  writeFileSync(
    configPath,
    JSON.stringify({
      server_id: SERVER_ID,
      url: `wss://127.0.0.1:${port}/ui/v1/ws`,
      fingerprint: FINGERPRINT,
      token_file: path.join(probeState, 'token.txt'),
      data_dir: probeData,
      product_profile_id: 'product-profile',
    }),
  );
  const probe: ProbeProcess = spawn(BINARY, [], {
    env: {...process.env, SERAFIMA_UI_CONFIG: configPath},
    stdio: ['pipe', 'pipe', 'pipe'],
  });
  probe.stderr.on('data', (chunk: Buffer) => process.stderr.write(`[probe] ${chunk}`));
  return {stack, probe, workDir, port};
}

export async function ensureNative(): Promise<NativeState> {
  if (state) return state;
  starting ??= start().then(ready => {
    state = ready;
    return ready;
  });
  return starting;
}

function rawRequest(current: NativeState, method: string, input: Record<string, unknown>): Promise<ProbeResponse> {
  const task = queue.then(
    () =>
      new Promise<ProbeResponse>((resolve, reject) => {
        const id = `c${++rawRequest.counter}`;
        let settled = false;
        const timer = setTimeout(() => {
          if (settled) return;
          settled = true;
          current.probe.stdout.off('data', onData);
          reject(new Error(`probe не ответил за 20s: ${method}`));
        }, 20_000);
        let buffer = '';
        const onData = (chunk: Buffer) => {
          buffer += chunk.toString('utf8');
          let line;
          while ((line = buffer.indexOf('\n')) >= 0) {
            const text = buffer.slice(0, line);
            buffer = buffer.slice(line + 1);
            if (!text.trim()) continue;
            let parsed: Record<string, unknown>;
            try {
              parsed = JSON.parse(text) as Record<string, unknown>;
            } catch {
              continue;
            }
            if (parsed['type'] !== 'response' || parsed['id'] !== id) continue;
            current.probe.stdout.off('data', onData);
            clearTimeout(timer);
            settled = true;
            resolve(parsed as unknown as ProbeResponse);
          }
        };
        current.probe.stdout.on('data', onData);
        current.probe.stdin.write(`${JSON.stringify({type: 'request', id, method, input})}\n`);
      }),
  );
  queue = task.catch(() => undefined);
  return task;
}
rawRequest.counter = 0;

export async function nativeRequest(method: string, input: Record<string, unknown>): Promise<ProbeResponse> {
  const current = await ensureNative();
  return rawRequest(current, method, input);
}

export async function nativeEvents(stream: string, cursor: number, limit: number): Promise<ProbeResponse> {
  const current = await ensureNative();
  return rawRequest(current, 'bridge.events', {stream, cursor, limit});
}

export function stopNative(): void {
  state?.probe.kill('SIGKILL');
  state?.stack.kill('SIGKILL');
  state = null;
  starting = null;
}


process.on('exit', () => stopNative());
