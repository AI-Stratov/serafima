
import type {UiBackendBinding, UiPluginContext} from '@serafima/ui-sdk';

export function primaryBinding(ctx: UiPluginContext): UiBackendBinding | null {
  const state = ctx.state as {bindings?: Readonly<Record<string, UiBackendBinding>>} | null;
  return state?.bindings?.['primary'] ?? null;
}
