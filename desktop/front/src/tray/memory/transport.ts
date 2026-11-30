import {shallowRef} from 'vue';
import {invoke} from '../tauriTransport';

export const MEMORY_KINDS = {
  rule: 'Правило',
  correction: 'Поправка',
  observation: 'Наблюдение',
} as const;
export type MemoryKind = keyof typeof MEMORY_KINDS;
export type MemoryAction = 'correct' | 'revoke' | 'redact';

export interface MemoryUnit {
  unit_id: string;
  unit_type: MemoryKind;
  body_raw: string;
  occurred_at: number;
  source_system: string;
  source_uri: string;
}

export interface MemoryDetail extends MemoryUnit {
  provenance: {redacted?: boolean};
}

export interface MemoryFilters {
  query?: string;
  scope?: string;
  kind?: MemoryKind;
  before_seq?: number;
  limit: number;
}

export interface MemoryPage {
  items: MemoryUnit[];
  has_more: boolean;
  next_before_seq: number | null;
}

export interface MemoryRequest {
  action: MemoryAction;
  unitId: string;
  requestId: string;
  text?: string;
}

export interface MemoryTransport {
  available(): Promise<boolean>;
  list(input: MemoryFilters): Promise<MemoryPage>;
  get(unitId: string): Promise<{found: boolean; unit: MemoryDetail | null}>;
  apply(request: MemoryRequest): Promise<unknown>;
  status(request: MemoryRequest): Promise<unknown>;
}

export const memoryTransport: MemoryTransport = {
  available: () => invoke('ui_tray_memory_available'),
  list: input => invoke('ui_tray_memory_list', {input}),
  get: unitId => invoke('ui_tray_memory_get', {unitId}),
  apply: request => invoke('ui_tray_memory_apply', {...request}),
  status: ({action, requestId}) => invoke('ui_tray_memory_status', {action, requestId}),
};

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object';
}

function confirms(receipt: unknown, request: MemoryRequest): boolean {
  if (!record(receipt)) return false;
  switch (request.action) {
    case 'revoke': return receipt.unit_id === request.unitId && receipt.revoked === true;
    case 'redact': return receipt.redacted_unit_id === request.unitId;
    case 'correct': return record(receipt.unit) && receipt.unit.unit_type === 'correction'
      && receipt.unit.target_unit_id === request.unitId;
  }
}

type Outcome = 'confirmed' | 'unknown';

const REJECTED_MEMORY_CODES = new Set([
  'bad_request', 'not_found', 'unsupported', 'forbidden',
  'feedback_loop_rejected', 'trust_tier_rejected', 'idempotency_conflict', 'request_id_conflict',
]);

export class MemoryOperations {
  readonly pending = shallowRef<MemoryRequest | null>(null);
  readonly busy = shallowRef(false);

  async run(request: MemoryRequest, transport: MemoryTransport, checkOnly = false): Promise<Outcome> {
    if (this.busy.value || (this.pending.value && request.requestId !== this.pending.value.requestId)) {
      throw new Error('Дождись результата текущей операции');
    }
    this.pending.value = request;
    this.busy.value = true;
    try {
      if (!checkOnly) {
        try {
          if (confirms(await transport.apply(request), request)) {
            this.pending.value = null;
            return 'confirmed';
          }
        } catch (err) {
          if (record(err) && typeof err.code === 'string' && REJECTED_MEMORY_CODES.has(err.code)) {
            this.pending.value = null;
            throw err;
          }
        }
      }
      if (confirms(await transport.status(request), request)) {
        this.pending.value = null;
        return 'confirmed';
      }
      return 'unknown';
    } finally {
      this.busy.value = false;
    }
  }
}

const sessions = new Map<string, MemoryOperations>();

export function memoryOperations(serverId: string): MemoryOperations {
  let operations = sessions.get(serverId);
  if (!operations) {
    operations = new MemoryOperations();
    sessions.set(serverId, operations);
  }
  return operations;
}
