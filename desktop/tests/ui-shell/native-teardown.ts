import {stopNative} from './native-server';

export default function nativeTeardown(): void {
  stopNative();
}
