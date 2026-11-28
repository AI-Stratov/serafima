import {expect, it} from 'vitest';
import vectors from './fixtures/ui-package-vectors.json';
import {
  EMPTY_CONTEXT_CONTRACT,
  parseBinding,
  parseEmptyContext,
  parseManagedReceipt,
  parseOwnerRef,
  parseUiRef,
  resolveBinding,
  UiSdkError,
} from '@serafima/ui-sdk';
import type {JsonObject} from '@serafima/ui-sdk';

type Vector = {readonly id: string; readonly family: string; readonly value: unknown};

const OWNED_PARSERS = {
  OwnerRef: parseOwnerRef,
  UiRef: parseUiRef,
  Binding: parseBinding,
  ManagedReceipt: parseManagedReceipt,
  [EMPTY_CONTEXT_CONTRACT]: parseEmptyContext,
} as const;

const OWNED_CODES = {
  OwnerRef: 'bad_owner_ref',
  UiRef: 'bad_ui_ref',
  Binding: 'bad_binding',
  ManagedReceipt: 'bad_receipt',
  [EMPTY_CONTEXT_CONTRACT]: 'bad_context',
} as const;

const DEFERRED_FAMILY = 'conversation.scope.v1';

const validVectors = vectors.valid as readonly Vector[];
const invalidVectors = vectors.invalid as readonly Vector[];

it('parses every valid ui-sdk owned vector', () => {
  for (const vector of validVectors) {
    const parse = OWNED_PARSERS[vector.family as keyof typeof OWNED_PARSERS];
    if (parse === undefined) {
      expect(vector.family, vector.id).toBe(DEFERRED_FAMILY);
      continue;
    }
    const parsed = parse(vector.value);
    expect(parsed, vector.id).not.toBeUndefined();
  }
});

it('rejects every invalid ui-sdk owned vector with its stable code', () => {
  for (const vector of invalidVectors) {
    const parse = OWNED_PARSERS[vector.family as keyof typeof OWNED_PARSERS];
    if (parse === undefined) {
      expect(vector.family, vector.id).toBe(DEFERRED_FAMILY);
      continue;
    }
    let error: unknown;
    try {
      parse(vector.value);
    } catch (caught) {
      error = caught;
    }
    expect(error, vector.id).toBeInstanceOf(UiSdkError);
    expect((error as UiSdkError).code, vector.id).toBe(OWNED_CODES[vector.family as keyof typeof OWNED_CODES]);
  }
});

it('keeps every frozen vector family either owned or explicitly deferred', () => {
  const families = new Set([...validVectors, ...invalidVectors].map(vector => vector.family));
  for (const family of families) {
    expect(
      Object.prototype.hasOwnProperty.call(OWNED_PARSERS, family) || family === DEFERRED_FAMILY,
      family,
    ).toBe(true);
  }
  expect(families.has(DEFERRED_FAMILY), 'frozen conversation.scope.v1 vectors present').toBe(true);
});

it('defers conversation.scope.v1 codecs to conversation-ui-contracts', () => {
  const conversation = validVectors.find(vector => vector.family === DEFERRED_FAMILY);
  expect(conversation, 'frozen valid conversation.scope.v1 vector present').toBeDefined();
  expect(() => parseEmptyContext(conversation?.value)).toThrow(UiSdkError);
  expect(parseEmptyContext({})).toEqual({});
});

it('resolves every frozen binding case as expected', () => {
  for (const testCase of vectors.binding_resolution_cases) {
    const binding = parseBinding(testCase.binding);
    const result = resolveBinding(binding, testCase.sources as Readonly<Record<string, JsonObject>>);
    expect(result, testCase.id).toEqual(testCase.expected);
  }
});
