import {afterEach, expect, test, vi} from 'vitest';
import {connectionMessage, connectionStatus, setupConnection, supportReport} from '../../front/src/distribution/connection';

afterEach(() => vi.unstubAllGlobals());

function native(value: unknown) {
  const invoke = vi.fn(async () => value);
  vi.stubGlobal('window', {__TAURI__: {core: {invoke}}});
  return invoke;
}

test('bootstrap setup uses only its dedicated native method and validates its save acknowledgement', async () => {
  const invoke = native({status: 'saved', restart_required: true});
  await setupConnection('{"public":"descriptor"}', 'private-key');
  expect(invoke.mock.calls).toEqual([['ui_connection_setup', {descriptor: '{"public":"descriptor"}', token: 'private-key'}]]);
  invoke.mockResolvedValue({status: 'saved', restart_required: false});
  await expect(setupConnection('{}', 'private-key')).rejects.toMatchObject({code: 'outcome_unknown'});
});

test.each([null, {}, {state: 'ready'}, {state: 'other', issue: null}, {state: ['ready'], issue: null}, {state: 'blocked', issue: {message: 'private-key'}}])('malformed bootstrap status is rejected without exposing its contents %#', async value => {
  native(value);
  await expect(connectionStatus()).rejects.toMatchObject({code: 'operation_failed'});
});

test('only known error codes select user text and arbitrary native messages never reach it', async () => {
  const invoke = native(null);
  invoke.mockRejectedValue({code: 'invalid_descriptor', message: 'private-key'});
  const error = await setupConnection('{}', 'private-key').catch(reason => reason);
  expect(error.message).not.toContain('private-key');
  expect(connectionMessage(error)).toContain('Данные сервера не подходят');
  expect(connectionMessage({code: 'private-key', message: 'private-key'})).not.toContain('private-key');
});

test('support report requires its versioned native schema', async () => {
  const invoke = native({schema: 'other', value: 'private-key'});
  await expect(supportReport()).rejects.toMatchObject({code: 'operation_failed'});
  invoke.mockResolvedValue({schema: 'serafima.support-report/1', checks: []});
  expect(JSON.parse(await supportReport())).toEqual({schema: 'serafima.support-report/1', checks: []});
});
