// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {afterEach, describe, expect, it, vi} from 'vitest';
import MemoryTab from '../../front/src/tray/memory/MemoryTab.vue';
import {
  MemoryOperations, type MemoryPage, type MemoryRequest, type MemoryTransport, type MemoryUnit,
} from '../../front/src/tray/memory/transport';

const unit: MemoryUnit = {
  unit_id: 'unit-atlas', unit_type: 'rule', body_raw: 'Проверить ночную сборку',
  occurred_at: 1795942100000, source_system: 'gitlab', source_uri: 'gitlab://demo/atlas',
};
const firstPage: MemoryPage = {items: [unit], has_more: false, next_before_seq: null};
function fixture() {
  return {
    available: vi.fn(async () => true),
    list: vi.fn<MemoryTransport['list']>().mockResolvedValue(firstPage),
    get: vi.fn<MemoryTransport['get']>().mockResolvedValue({found: true, unit: {...unit, provenance: {}}}),
    apply: vi.fn<MemoryTransport['apply']>(),
    status: vi.fn<MemoryTransport['status']>(),
  };
}
function openWindow(api: MemoryTransport, serverId = crypto.randomUUID()) {
  return mount(MemoryTab, {props: {serverId, transport: api}, attachTo: document.body});
}
function defer<T>() {
  let settle!: (value: T) => void;
  const promise = new Promise<T>(resolve => { settle = resolve; });
  return {promise, settle};
}
afterEach(() => { vi.useRealTimers(); document.body.replaceChildren(); });

describe('память', () => {
  it('не принимает устаревший поиск и передаёт scope, kind и курсор следующей страницы', async () => {
    vi.useFakeTimers({toFake: ['setTimeout', 'clearTimeout']});
    const api = fixture();
    const old = defer<MemoryPage>();
    api.list.mockReturnValueOnce(old.promise);
    const window = openWindow(api);
    await flushPromises();
    await window.get('input[type=search]').setValue('сборка');
    await window.get('input[placeholder]').setValue('repo:demo/atlas');
    await window.get('select').setValue('rule');
    api.list.mockResolvedValueOnce({...firstPage, has_more: true, next_before_seq: 18});
    await vi.advanceTimersByTimeAsync(200);
    await flushPromises();
    old.settle({items: [], has_more: false, next_before_seq: null});
    await flushPromises();
    expect(api.list.mock.lastCall?.[0]).toEqual({query: 'сборка', scope: 'repo:demo/atlas', kind: 'rule', limit: 20});
    expect(window.find('[data-unit]').exists()).toBe(true);
    await window.get('button:last-child.tray-btn').trigger('click');
    expect(api.list.mock.lastCall?.[0].before_seq).toBe(18);
    window.unmount();
  });

  it('проверяет причину, передаёт исходную запись и закрывает только подтверждение по Escape', async () => {
    const api = fixture();
    api.apply.mockResolvedValue({redacted_unit_id: unit.unit_id});
    const window = openWindow(api);
    await flushPromises();
    await window.get('[data-unit]').trigger('click');
    await flushPromises();
    await window.get('details button').trigger('click');
    const cancel = window.get('dialog button[type=button]');
    expect(document.activeElement).toBe(cancel.element);
    expect(window.get('dialog button[type=submit]').attributes('disabled')).toBeDefined();
    await window.get('dialog').trigger('keydown', {key: 'Escape'});
    expect(window.find('dialog').exists()).toBe(false);
    expect(window.find('.memory-detail').exists()).toBe(true);
    await window.get('details button').trigger('click');
    await window.get('textarea').setValue('   ');
    expect(window.get('dialog button[type=submit]').attributes('disabled')).toBeDefined();
    await window.get('textarea').setValue('  Устарело  ');
    await window.get('form').trigger('submit');
    await flushPromises();
    expect(api.apply).toHaveBeenCalledWith({action: 'redact', text: 'Устарело', unitId: unit.unit_id, requestId: expect.any(String)});
    expect(window.find('.memory-detail').exists()).toBe(false);
    expect(api.list).toHaveBeenCalledTimes(2);
    window.unmount();
  });

  it('сохраняет исходный requestId для поправки при потере ответа и смене вкладки', async () => {
    const api = fixture();
    api.apply.mockRejectedValueOnce({code: 'timeout'});
    api.status.mockResolvedValue({status: 'unknown'});
    const id = crypto.randomUUID();
    const window = openWindow(api, id);
    await flushPromises();
    await window.get('[data-unit]').trigger('click');
    await flushPromises();
    await window.get('.memory-detail .tray-card-actions button').trigger('click');
    expect((window.get('textarea').element as HTMLTextAreaElement).value).toBe(unit.body_raw);
    expect(window.get('button[type=submit]').attributes('disabled')).toBeDefined();
    await window.get('textarea').setValue('Новый текст');
    await window.get('form').trigger('submit');
    await flushPromises();
    const request = api.apply.mock.calls[0]?.[0];
    expect(api.status).toHaveBeenCalledWith(request);
    window.unmount();
    api.status.mockResolvedValueOnce({unit: {unit_type: 'correction', target_unit_id: unit.unit_id}});
    const reopened = openWindow(api, id);
    await flushPromises();
    expect(api.status).toHaveBeenLastCalledWith(request);
    expect(api.apply).toHaveBeenCalledTimes(1);
    expect(reopened.text()).toContain('Поправка сохранена');
    reopened.unmount();
  });

  it('открывает запись без URI и возвращает в список по Escape', async () => {
    const api = fixture();
    api.get.mockResolvedValueOnce({found: true, unit: {...unit, source_system: 'user_ui', source_uri: '', provenance: {}}});
    const window = openWindow(api);
    await flushPromises();
    await window.get('[data-unit]').trigger('click');
    await flushPromises();
    expect(window.get('dd').text()).toBe('Записано вручную');
    await window.get('details summary').trigger('keydown', {key: 'Escape'});
    expect(window.find('.memory-detail').exists()).toBe(false);
    expect(document.activeElement).toBe(window.get('[data-unit]').element);
    window.unmount();
  });

  it('убирает из выдачи запись, которую затёрли после поиска', async () => {
    const api = fixture();
    api.get.mockResolvedValueOnce({found: true, unit: {...unit, body_raw: '[REDACTED]', provenance: {redacted: true}}});
    api.list.mockResolvedValueOnce(firstPage).mockResolvedValueOnce({...firstPage, items: []});
    const window = openWindow(api);
    await flushPromises();
    await window.get('[data-unit]').trigger('click');
    await flushPromises();
    expect(window.text()).toContain('Запись больше недоступна');
    expect(window.find('.memory-detail').exists()).toBe(false);
    expect(window.find('[data-unit]').exists()).toBe(false);
    window.unmount();
  });

  it('различает профиль без памяти и отказ сети', async () => {
    const api = fixture();
    api.available.mockRejectedValueOnce({code: 'disconnected'}).mockResolvedValueOnce(false);
    const window = openWindow(api);
    await flushPromises();
    expect(window.text()).not.toContain('память отключена');
    await window.get('button.tray-btn').trigger('click');
    await flushPromises();
    expect(window.text()).toContain('В этом профиле память отключена');
    expect(api.list).not.toHaveBeenCalled();
    window.unmount();
  });

  it.each(['feedback_loop_rejected', 'trust_tier_rejected', 'idempotency_conflict', 'request_id_conflict'])(
    'сохраняет редактируемый текст после окончательного отказа %s', async code => {
      const api = fixture();
      api.apply.mockRejectedValue({code});
      const window = openWindow(api);
      await flushPromises();
      await window.get('[data-unit]').trigger('click');
      await flushPromises();
      await window.get('.memory-detail .tray-card-actions button').trigger('click');
      await window.get('textarea').setValue('Новый текст');
      await window.get('form').trigger('submit');
      await flushPromises();
      expect(api.status).not.toHaveBeenCalled();
      expect(window.get<HTMLTextAreaElement>('dialog textarea').element.value).toBe('Новый текст');
      expect(window.get('dialog [type="submit"]').attributes('disabled')).toBeUndefined();
      expect(window.get('dialog [role=alert]').text()).not.toBe('');
      window.unmount();
    },
  );

  it('запрещает вторую отправку во время отзыва и принимает только подтверждение исходной записи', async () => {
    const api = fixture();
    const ops = new MemoryOperations();
    const result = defer<unknown>();
    api.apply.mockReturnValueOnce(result.promise);
    api.status.mockResolvedValue({unit_id: 'другая', revoked: true});
    const request: MemoryRequest = {requestId: crypto.randomUUID(), action: 'revoke', unitId: unit.unit_id};
    const first = ops.run(request, api);
    await expect(ops.run(request, api)).rejects.toThrow('Дождись');
    result.settle({status: 'unknown'});
    expect(await first).toBe('unknown');
    expect(ops.pending.value).toEqual(request);
    api.status.mockResolvedValueOnce({unit_id: unit.unit_id, revoked: true});
    expect(await ops.run(request, api, true)).toBe('confirmed');
    expect(api.apply).toHaveBeenCalledTimes(1);
    expect(ops.pending.value).toBeNull();
  });
});
