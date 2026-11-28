#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
MODE="${1:---fixture}"
case "$MODE" in --generated|--fixture) ;; *) exit 2 ;; esac
WORK="$(mktemp -d "${TMPDIR:-/tmp}/serafima-external-consumer-XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
if [ "$MODE" = --generated ]; then
  EVIDENCE="${UI_TEMPLATE_EVIDENCE_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/serafima-template-evidence-XXXXXX")}"
else
  EVIDENCE="${UI_EXTERNAL_CONSUMER_EVIDENCE_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/serafima-external-evidence-XXXXXX")}"
fi
SDK_PYTHON="${SERAFIMA_SCAFFOLD_PYTHON:-$PWD/../platform/sdk/packages/plugin-sdk/.venv/bin/python}"
PRODUCT_PYTHON="${SERAFIMA_PRODUCT_PYTHON:-$PWD/../product/.venv/bin/python}"
test -x "$SDK_PYTHON"
test -x "$PRODUCT_PYTHON"
test -x "${SERAFIMA_DEVELOPER_NATIVE_PROBE:?Задайте accepted remote --probe-ui binary}"
mkdir -p "$EVIDENCE" "$WORK/generated" "$WORK/wheels" "$WORK/local-wheels" "$WORK/consumer/node_modules/@serafima"
EVIDENCE="$(cd "$EVIDENCE" && pwd -P)"
GENERATED="$WORK/generated/serafima-external-consumer"
if [ "$MODE" = --generated ]; then
  "$SDK_PYTHON" -m serafima_plugin_sdk.cli init serafima-external-consumer \
    --package serafima_external_consumer --plugin-id test.external.consumer \
    --title 'Независимый плагин' --template managed-ui \
    --source "${SERAFIMA_TEMPLATE_SOURCE:-$PWD/../platform/plugin-template}" --output-dir "$WORK/generated"
else
  FIXTURE="$PWD/tests/ui-shell/external-consumer-fixture"
  mkdir -p "$GENERATED/src/serafima_external_consumer/resources/docs/usage" "$GENERATED/frontend"
  cp "$FIXTURE/pyproject.toml" "$GENERATED/pyproject.toml"
  cp "$FIXTURE/plugin.py" "$GENERATED/src/serafima_external_consumer/plugin.py"
  touch "$GENERATED/src/serafima_external_consumer/__init__.py"
  cp "$FIXTURE/contributions.toml" "$GENERATED/src/serafima_external_consumer/resources/contributions.toml"
  cp "$FIXTURE/basics.md" "$GENERATED/src/serafima_external_consumer/resources/docs/usage/basics.md"
  cp "$FIXTURE/frontend.ts" "$GENERATED/frontend/index.ts"
  "$PRODUCT_PYTHON" - "$GENERATED/frontend" <<'PY'
from pathlib import Path
import json
import sys

root = Path(sys.argv[1])
root.joinpath("package.json").write_text(json.dumps({"name":"@serafima/serafima-external-consumer-ui","version":"0.1.0","type":"module","main":"./dist/index.js","files":["dist"],"scripts":{"build":"vite build"},"peerDependencies":{"vue":">=3.5.0 <3.6.0"},"dependencies":{"@serafima/ui-sdk":"0.1.0"}}))
root.joinpath("vite.config.js").write_text("export default {build:{lib:{entry:'index.ts',formats:['es'],fileName:'index'},rollupOptions:{external:['vue','@serafima/ui-sdk']}}};\n")
PY
fi
if [ "$MODE" = --generated ] && [ -f "$GENERATED/examples/client-profile.json" ]; then
  cp "$GENERATED/examples/client-profile.json" "$EVIDENCE/generated-client-profile.json"
fi
"$PRODUCT_PYTHON" - "$GENERATED" "$EVIDENCE" <<'PY'
from pathlib import Path
import hashlib
import json
import sys

project, evidence = map(Path, sys.argv[1:])
inventory = {str(p.relative_to(project)):hashlib.sha256(p.read_bytes()).hexdigest() for p in project.rglob('*') if p.is_file()}
(evidence / 'generated-source-before.json').write_text(json.dumps(inventory,sort_keys=True,indent=2)+'\n')
PY
for project in ../platform/frontend-sdk ../plugins/assistant/frontend-contracts ../plugins/assistant/frontend ../plugins/cabinet-ui ../plugins/workspace-ui; do
  (cd "$project" && PATH="$OLDPWD/node_modules/.bin:$PATH" npm run build)
done
ln -s "$PWD/node_modules" "$GENERATED/frontend/node_modules"
(cd "$GENERATED/frontend" && PATH="$OLDPWD/node_modules/.bin:$PATH" npm run build)
for project in ../platform/sdk/packages/plugin-api ../platform/sdk/packages/plugin-sdk ../plugins/work ../plugins/runner-bridge ../plugins/verify-repo ../plugins/orchestration-single ../plugins/agent-basic ../plugins/assistant ../plugins/model-glm ../plugins/client-gateway ../plugins/ui-catalog ../plugins/tools-work-report ../plugins/tools-router ../plugins/workspace ../plugins/integration-gitlab "$GENERATED"; do
  project="$(cd "$project" && pwd -P)"
  poetry -C "$project" build --format wheel --output "$WORK/local-wheels"
done
LOCK_SOURCE="${SERAFIMA_EXTERNAL_PYTHON_LOCK:-$PWD/../product/poetry.lock}"
cp "$LOCK_SOURCE" "$EVIDENCE/product-poetry.lock"
"$PRODUCT_PYTHON" - "$LOCK_SOURCE" "$PWD/../product/pyproject.toml" "$WORK" <<'PY'
from pathlib import Path
import sys
import tomllib

lock, project, work = map(Path, sys.argv[1:])
packages = tomllib.loads(lock.read_text())["package"]
work.joinpath('constraints.txt').write_text(''.join(f"{p['name']}=={p['version']}\n" for p in packages if p.get('source',{}).get('type') not in {'directory','file','git'}))
host = tomllib.loads(project.read_text())["tool"]["poetry"]["group"]["host"]["dependencies"]
work.joinpath('host-requirements.txt').write_text('\n'.join(host)+'\n')
PY
"$PRODUCT_PYTHON" -m pip download --only-binary=:all: --dest "$WORK/wheels" --find-links "$WORK/local-wheels" \
  --constraint "$WORK/constraints.txt" --requirement "$WORK/host-requirements.txt" "$WORK/local-wheels/"*.whl
"$PRODUCT_PYTHON" - "$LOCK_SOURCE" "$WORK/wheels" "$WORK/local-wheels" "$EVIDENCE" <<'PY'
from pathlib import Path
import hashlib
import json
import sys
import tomllib

lock, wheels, local, evidence = map(Path, sys.argv[1:])
approved = {entry['hash'].removeprefix('sha256:') for package in tomllib.loads(lock.read_text())['package'] for entry in package['files']}
local_hashes = {hashlib.sha256(p.read_bytes()).hexdigest() for p in local.glob('*.whl')}
closure = {}
for wheel in wheels.glob('*.whl'):
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if digest not in approved | local_hashes:
        raise ValueError('Wheel отсутствует в Product lock/normal build: '+wheel.name)
    closure[wheel.name] = {'sha256':digest,'origin':'local build' if digest in local_hashes else 'Product poetry.lock'}
(evidence / 'runtime-wheelhouse.json').write_text(json.dumps(closure,indent=2)+'\n')
PY
"$PRODUCT_PYTHON" -m venv "$WORK/runtime"
RUNTIME_PYTHON="$WORK/runtime/bin/python"
"$RUNTIME_PYTHON" -m pip install --no-index --find-links "$WORK/wheels" --requirement "$WORK/host-requirements.txt" "$WORK/local-wheels/"*.whl
"$RUNTIME_PYTHON" -m pip check > "$EVIDENCE/runtime-pip-check.log"
INSTALLED="$("$RUNTIME_PYTHON" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"
cp "$WORK/local-wheels/"*.whl "$EVIDENCE/"
cp "$WORK/host-requirements.txt" "$EVIDENCE/runtime-requirements.txt"
for project in ../platform/frontend-sdk ../plugins/assistant/frontend-contracts ../plugins/assistant/frontend ../plugins/cabinet-ui ../plugins/workspace-ui "$GENERATED/frontend"; do
  (cd "$project" && PATH="$OLDPWD/node_modules/.bin:$PATH" npm pack --pack-destination "$EVIDENCE" >/dev/null)
done
"$PRODUCT_PYTHON" - "$EVIDENCE" "$WORK/consumer" "$GENERATED" <<'PY'
from pathlib import Path
import hashlib
import json
import sys
import tarfile
import zipfile

evidence, consumer, project = map(Path, sys.argv[1:])
artifacts = {}
for archive in evidence.glob('*.tgz'):
    with tarfile.open(archive) as package:
        metadata = json.loads(package.extractfile('package/package.json').read())
        destination = consumer / 'node_modules' / metadata['name']
        destination.mkdir(parents=True,exist_ok=True)
        for member in package.getmembers():
            relative = Path(member.name).relative_to('package')
            if '..' in relative.parts or member.issym() or member.islnk():
                raise ValueError('Недопустимый путь npm package')
            if member.isfile():
                target = destination / relative
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(package.extractfile(member).read())
    artifacts[archive.name]={'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'package':metadata}
for wheel in evidence.glob('*.whl'):
    artifacts[wheel.name]={'sha256':hashlib.sha256(wheel.read_bytes()).hexdigest()}
(evidence / 'artifacts.json').write_text(json.dumps(artifacts,indent=2)+'\n')
before = json.loads((evidence/'generated-source-before.json').read_text())
after = {name:hashlib.sha256((project/name).read_bytes()).hexdigest() for name in before}
if before != after:
    raise ValueError('Generated source изменился при packaging')
(evidence/'generated-source-after.json').write_text(json.dumps(after,sort_keys=True,indent=2)+'\n')
with zipfile.ZipFile(next(evidence.glob('serafima_plugin_sdk-*.whl'))) as wheel:
    names=wheel.namelist()
    if any('plugin-template' in name or 'cookiecutter' in name for name in names):
        raise ValueError('Template неожиданно входит в SDK wheel')
    (evidence/'sdk-wheel-inventory.json').write_text(json.dumps(names,indent=2)+'\n')
PY
ln -s "$PWD/node_modules/vue" "$WORK/consumer/node_modules/vue"
"$PRODUCT_PYTHON" -I -B tests/ui-shell/developer-artifacts.py "$PWD/../product" "$EVIDENCE" "$WORK/consumer"
mv "$GENERATED" "$WORK/source-unavailable"
"$RUNTIME_PYTHON" -I -m serafima_plugin_sdk.cli check --installed serafima_external_consumer.plugin:create --distribution serafima-external-consumer > "$EVIDENCE/installed-sdk-check.log"
if [ "$MODE" = --generated ]; then
  PLAYWRIGHT_BROWSERS_PATH=0 node tests/ui-shell/template-render.mjs "$WORK/consumer" "$INSTALLED" "$WORK/state" "$EVIDENCE" "$RUNTIME_PYTHON"
else
  PLAYWRIGHT_BROWSERS_PATH=0 node tests/ui-shell/external-consumer-render.mjs "$WORK/consumer" "$INSTALLED" "$WORK/state" "$EVIDENCE" "$RUNTIME_PYTHON"
fi
