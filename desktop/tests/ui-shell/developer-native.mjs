import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {createHash} from 'node:crypto';
import {readFile, writeFile} from 'node:fs/promises';
import {join} from 'node:path';

export async function bounded(promise, ms, label) {
  let timer;
  try {return await Promise.race([promise, new Promise((_, reject) => {timer = setTimeout(() => reject(new Error(label)), ms);})]);}
  finally {clearTimeout(timer);}
}

export class JsonProcess {
  constructor(binary, argv, label, report, product = false) {
    this.label = label;
    this.product = product;
    this.sequence = 0;
    this.waiters = new Map();
    this.stderr = '';
    this.child = spawn(binary, argv, {stdio: ['pipe', 'pipe', 'pipe'], env: {...process.env, PYTHONPATH: ''}});
    this.child.stdin.on('error', () => {});
    this.record = {label, binary, argv, pid: this.child.pid, state: 'running'};
    report.processes.push(this.record);
    this.ready = new Promise((yes, no) => {this.readyYes = yes; this.readyNo = no;});
    createInterface({input: this.child.stdout}).on('line', line => {
      let frame;
      try {frame = JSON.parse(line);} catch {return;}
      if (frame.ready) this.readyYes(frame);
      else if (frame.type === 'event') this.onEvent?.(frame);
      else this.waiters.get(String(frame.id))?.(frame);
    });
    this.child.stderr.on('data', chunk => {this.stderr += chunk;});
    this.exit = new Promise((yes, no) => {
      this.child.once('error', error => {this.readyNo(error); no(error);});
      this.child.once('close', (code, signal) => {Object.assign(this.record, {state: 'exited', code, signal}); this.readyNo(new Error(`${label} exited ${code}`)); yes();});
    });
    this.ready.catch(() => {});
  }
  async request(method, args = {}) {
    const id = `${this.label}-${++this.sequence}`;
    try {
      return await bounded(Promise.race([
        new Promise(done => {
          this.waiters.set(id, done);
          this.child.stdin.write(JSON.stringify(this.product ? {id, op: method, args} : {id, method, args}) + '\n');
        }),
        this.exit.then(() => {throw new Error(`${this.label} exited during ${method}: ${this.stderr}`);}),
      ]), 25_000, `${this.label} timeout ${method}`);
    } finally {this.waiters.delete(id);}
  }
  async close() {
    this.child.stdin.end();
    try {await bounded(this.exit, 12_000, `${this.label} shutdown timeout`);}
    catch (error) {this.child.kill('SIGKILL'); await this.exit; throw error;}
    assert.equal(this.record.code, 0, this.stderr);
  }
}

export function nativeArgs(command, args = {}) {
  const map = {
    ui_query: () => ({ctx: args.ctx, query_id: args.queryId, input: args.input}),
    ui_command: () => ({ctx: args.ctx, command_id: args.commandId, input: args.input, expected_resource_revision: args.expectedResourceRevision}),
    ui_command_status: () => ({ctx: args.ctx, operation_id: args.operationId}),
    ui_command_retry: () => ({ctx: args.ctx, operation_id: args.operationId}),
    ui_docs_read: () => ({ctx: args.ctx, doc_id: args.docId, section_id: args.sectionId}),
    ui_draft_save: () => ({ctx: args.ctx, key: args.key, value: args.value, draft_schema_version: args.draftSchemaVersion}),
    ui_text_read: () => ({kind: args.kind, conversation_id: args.conversationId, turn_id: args.turnId, before_seq: args.beforeSeq, limit: args.limit}),
  };
  return map[command]?.() ?? args;
}

export async function runtime({desktop, product, consumer, installed, state, evidence, python, profile, report}) {
  const binary = process.env.SERAFIMA_DEVELOPER_NATIVE_PROBE;
  assert(binary, 'Задайте SERAFIMA_DEVELOPER_NATIVE_PROBE: accepted remote app binary с --probe-ui');
  report.processes = [];
  report.nativeBinary = {path: binary, sha256: createHash('sha256').update(await readFile(binary)).digest('hex')};
  const backend = new JsonProcess(python, ['-I', '-B', join(desktop, 'tests/ui-shell/developer-backend.py'), '--product', product, '--backend', join(desktop, '../platform/host/src/backend'), '--installed', installed, '--state', state, '--client-profile', profile], 'host', report);
  let native;
  const api = {
    calls: [],
    onEvent: null,
    async startNative(config) {
      native = new JsonProcess(binary, ['--probe-ui', '--remote-config', config], `native-${report.processes.length}`, report, true);
      native.onEvent = frame => api.onEvent?.(frame);
      const identity = await native.request('ui_product_info');
      assert(identity.ok, JSON.stringify(identity));
      report.identity = identity.result;
      const status = await native.request('ui_connection_status');
      assert.deepEqual(status.result, {state: 'ready', issue: null});
    },
    async rpc(command, args = {}) {
      if (!command.startsWith('ui_')) {
        if (['restart', 'incompatible'].includes(command)) await native.close();
        const response = await backend.request(command, args);
        if (response.ok && ['restart', 'incompatible'].includes(command)) await api.startNative(api.config);
        if (command === 'report' && response.ok) response.result.calls = api.calls;
        return response;
      }
      api.calls.push({command, args});
      if (command === 'ui_text_subscribe') return {ok: true, result: null};
      return await native.request(command, nativeArgs(command, args));
    },
    async close() {
      const failures = [];
      for (const child of [native, backend]) if (child) {
        try {await child.close();} catch (error) {failures.push(String(error));}
        await writeFile(join(evidence, child.label + '-stderr.log'), child.stderr);
      }
      assert.deepEqual(failures, []);
    },
  };
  try {
    const ready = await bounded(backend.ready, 30_000, 'developer Host startup timeout');
    api.config = ready.config;
    report.origins = ready.origins;
    await api.startNative(ready.config);
    return api;
  } catch (error) {await api.close(); throw error;}
}
