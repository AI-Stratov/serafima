import type {UiBridge} from '@serafima/ui-sdk';
import {UiSdkError} from '@serafima/ui-sdk';
import {isTauriRuntime, productBridge} from './product';

export function unavailableBridge(): UiBridge {
  const reject = (): never => {
    throw new UiSdkError('native_unavailable', 'native bridge is not connected yet');
  };
  return {
    catalogGet: () => Promise.reject(reject()),
    query: () => Promise.reject(reject()),
    command: () => Promise.reject(reject()),
    commandStatus: () => Promise.reject(reject()),
    retryCommand: () => Promise.reject(reject()),
    docsRead: () => Promise.reject(reject()),
    draftRead: () => Promise.reject(reject()),
    draftSave: () => Promise.reject(reject()),
    draftDelete: () => Promise.reject(reject()),
    openSurface: () => Promise.reject(reject()),
  };
}


export function defaultBridge(): UiBridge {
  return isTauriRuntime() ? productBridge() : unavailableBridge();
}
