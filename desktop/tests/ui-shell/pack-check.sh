#!/usr/bin/env bash

set -euo pipefail
cd "$(dirname "$0")/../.."

PACK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ui6-pack-check-XXXXXX")"
trap 'rm -rf "$PACK_DIR"' EXIT

(cd ../platform/frontend-sdk && npm pack --pack-destination "$PACK_DIR" >/dev/null)
TGZ="$(ls "$PACK_DIR"/serafima-ui-sdk-*.tgz)"
echo "packed: $TGZ"

FILES="$(tar -tzf "$TGZ" | sed 's|^package/||')"
for required in package.json dist/index.js dist/index.d.ts dist/types.d.ts dist/declarations.d.ts dist/codecs.d.ts dist/runtime.d.ts dist/slots.d.ts dist/context.d.ts; do
  echo "$FILES" | grep -qx "$required" || { echo "нет $required в tarball"; exit 1; }
done
for forbidden in src/ tests/ vitest.config.ts tsconfig.json tsconfig.dist.json; do
  echo "$FILES" | grep -q "$forbidden" && { echo "лишнее $forbidden в tarball"; exit 1; }
done

CONSUMER="$PACK_DIR/consumer"
mkdir -p "$CONSUMER/src"
cat > "$CONSUMER/package.json" <<JSON
{"name":"ui-sdk-consumer","private":true,"type":"module","dependencies":{"@serafima/ui-sdk":"file:$TGZ"},"devDependencies":{"typescript":"5.9.3"}}
JSON
cat > "$CONSUMER/tsconfig.json" <<JSON
{"compilerOptions":{"target":"es2022","module":"esnext","moduleResolution":"bundler","strict":true,"noEmit":true,"skipLibCheck":true},"include":["src"]}
JSON
cat > "$CONSUMER/src/index.ts" <<'TS'
import {
  UiSdkError,
  parseUiCatalog,
  type JsonObject,
  type UiBridgeContext,
  type UiCatalog,
  type UiCommandStatus,
  type UiDraftKey,
  type UiDocsReadInput,
} from '@serafima/ui-sdk';

const raw: JsonObject = {
  ui_api: '1',
  server_id: 'srv',
  host_epoch: 'epoch-1',
  catalog_revision: 'r1',
  ui_catalog_revision: 'ur1',
  instance_ids: ['formatter_a'],
  declarations: [
    {
      owner_instance_id: 'formatter_a',
      kind: 'ui.surface',
      local_id: 'case_form',
      payload: {
        title: 'Формат текста',
        presentation: 'route',
        context_contract: 'ui.empty.v1',
        content: {type: 'form', form: {local_id: 'case_form'}},
      },
    },
  ],
  command_definitions: [
    {instance_id: 'formatter_a', command_id: 'set_case', definition_sha256: 'def-1'},
  ],
};
const catalog: UiCatalog = parseUiCatalog(raw);
if (catalog.declarations.length !== 1 || catalog.catalog_revision !== 'r1') {
  throw new UiSdkError('bad_catalog', 'pack-check fixture разобран неверно');
}
const ctx = {catalog_token: null} as UiBridgeContext;
const status: Promise<UiCommandStatus> = Promise.resolve({
  operation_id: 'op-1',
  status: 'known',
  receipt: null,
  error: null,
});
const draft: UiDraftKey = {owner: {source: 'client', instance_id: 'formatter_a'}, surface: {owner: {source: 'client', instance_id: 'formatter_a'}, kind: 'surface', local_id: 'case_form'}, context_contract: 'ctx.v1', scope_key: 's1'};
const docs: UiDocsReadInput = {doc_id: 'doc:guide', section_id: 'intro', host_epoch: 'epoch-1', catalog_revision: 'r1'};
export {catalog, ctx, status, draft, docs};
TS

mkdir -p "$CONSUMER/node_modules/@serafima/ui-sdk"
tar -xzf "$TGZ" --strip-components=1 -C "$CONSUMER/node_modules/@serafima/ui-sdk"
ln -s "$PWD/node_modules/vue" "$CONSUMER/node_modules/vue"
node node_modules/typescript/bin/tsc -p "$CONSUMER/tsconfig.json"
echo "pack-check ok: tarball состав + consumer компилируется"

ASSISTANT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ui7-pack-check-XXXXXX")"
trap 'rm -rf "$PACK_DIR" "$ASSISTANT_DIR"' EXIT

(cd ../plugins/assistant/frontend && npm pack --pack-destination "$ASSISTANT_DIR" >/dev/null)
ATGZ="$(ls "$ASSISTANT_DIR"/serafima-assistant-ui-*.tgz)"
echo "packed: $ATGZ"

AFILES="$(tar -tzf "$ATGZ" | sed 's|^package/||')"
for required in package.json dist/index.js dist/assistant-ui.css dist/index.d.ts dist/panel.d.ts dist/text.d.ts dist/AssistantPanel.vue.d.ts licenses/marked-18.2.0.txt licenses/dompurify-3.4.17.txt; do
  echo "$AFILES" | grep -qx "$required" || { echo "нет $required в tarball"; exit 1; }
done
for forbidden in src/ tests/ vitest.config.ts tsconfig.json; do
  echo "$AFILES" | grep -q "$forbidden" && { echo "лишнее $forbidden в tarball"; exit 1; }
done

ACONSUMER="$ASSISTANT_DIR/consumer"
mkdir -p "$ACONSUMER/src"
cat > "$ACONSUMER/package.json" <<JSON
{"name":"assistant-ui-consumer","private":true,"type":"module","dependencies":{"@serafima/assistant-ui":"file:$ATGZ","@serafima/ui-sdk":"file:$TGZ"},"devDependencies":{"typescript":"5.9.3"}}
JSON
cat > "$ACONSUMER/tsconfig.json" <<JSON
{"compilerOptions":{"target":"es2022","module":"esnext","moduleResolution":"bundler","strict":true,"noEmit":true,"skipLibCheck":true},"include":["src"]}
JSON
cat > "$ACONSUMER/src/index.ts" <<'TS'
import {
  activeTurnOf,
  draftScopeKey,
  mergeTurns,
  outboxActions,
  shouldSend,
  type AssistantTextClient,
  type TextEntry,
  type TextSnapshot,
} from '@serafima/assistant-ui';

const client: AssistantTextClient = {
  snapshot: () => Promise.resolve({cursor: 0, connected: false, hello: null, commands: []} satisfies TextSnapshot),
  history: () => Promise.resolve({entries: [] satisfies TextEntry[], next_before_seq: null}),
  get: () => Promise.reject(new Error('Turn not found')),
  submit: () => Promise.resolve({local_id: 'l1'}),
  cancel: () => Promise.resolve(null),
  retry: () => Promise.resolve(null),
  discard: () => Promise.resolve(null),
  subscribe: () => Promise.resolve(() => undefined),
};
const entries: TextEntry[] = [];
const messages = mergeTurns(entries, [], 'a');
if (!shouldSend(false, false) || shouldSend(false, true) || outboxActions('pending').length !== 0) {
  throw new Error('panel logic рассогласована');
}
if (draftScopeKey('a') !== 'assistant:a' || messages.length !== 0 || activeTurnOf(entries) !== null) {
  throw new Error('panel logic рассогласована');
}
export {client, messages};
TS

mkdir -p "$ACONSUMER/node_modules/@serafima/assistant-ui" "$ACONSUMER/node_modules/@serafima/ui-sdk"
tar -xzf "$ATGZ" --strip-components=1 -C "$ACONSUMER/node_modules/@serafima/assistant-ui"
tar -xzf "$TGZ" --strip-components=1 -C "$ACONSUMER/node_modules/@serafima/ui-sdk"
ln -s "$PWD/node_modules/vue" "$ACONSUMER/node_modules/vue"
node node_modules/typescript/bin/tsc -p "$ACONSUMER/tsconfig.json"
echo "pack-check ok: assistant-ui tarball состав + consumer компилируется"
PLAYWRIGHT_BROWSERS_PATH=0 node tests/ui-shell/packed-render.mjs "$ACONSUMER" "${UI_PACK_EVIDENCE_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/serafima-packed-evidence-XXXXXX")}"
