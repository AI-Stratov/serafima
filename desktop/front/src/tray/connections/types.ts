import type {CabinetCommandResult, CabinetFormPayload} from '../../forms/cabinet';

export interface CatalogVersion {
  readonly host_epoch: string;
  readonly catalog_revision: string;
}

export interface ConnectionView {
  readonly instance_id: string;
  readonly local_id: string;
  readonly payload: Omit<CabinetFormPayload, 'fields'> & {
    readonly fields: readonly (CabinetFormPayload['fields'][number] & {readonly type: 'text' | 'select'})[];
    readonly title: string;
    readonly group: 'connections';
    readonly order: number;
    readonly revision_field: string;
  };
}

export interface ConnectionCatalog extends CatalogVersion {
  readonly views: readonly ConnectionView[];
}

export type ConnectionRef = CatalogVersion & Pick<ConnectionView, 'instance_id' | 'local_id'>;

export interface ConnectionTransport {
  list(): Promise<ConnectionCatalog>;
  read(view: ConnectionRef): Promise<unknown>;
  apply(view: ConnectionRef, actionId: string, input: Record<string, string>, expectedRevision: string): Promise<CabinetCommandResult>;
}
