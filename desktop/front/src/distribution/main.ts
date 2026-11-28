import '../shell/appearance';
import {createApp} from 'vue';
import RemoteShell from './RemoteShell.vue';
import {expectedIdentity, identityMismatch, type ExpectedIdentity} from './identity';
import {productInfo} from '../shell/product';

function showRejection(reason: string): void {
  const app = document.querySelector('#app');
  if (app) {
    app.innerHTML = `<p data-testid="ui-identity-mismatch">Интерфейс недоступен: продукт не совпал (${reason})</p>`;
  }
}

async function start(): Promise<void> {
  let expected: ExpectedIdentity;
  try {
    expected = expectedIdentity();
  } catch {
    showRejection('identity_unavailable');
    return;
  }
  let native: unknown;
  try {
    native = await productInfo();
  } catch {
    showRejection('native_identity_unavailable');
    return;
  }
  const mismatch = identityMismatch({...expected}, native);
  if (mismatch) {
    showRejection(mismatch);
    return;
  }
  createApp(RemoteShell).mount('#app');
}

void start();
