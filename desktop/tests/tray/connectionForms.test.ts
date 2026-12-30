// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {defineComponent} from 'vue';
import {describe, expect, it, vi} from 'vitest';
import {useCabinetForm} from '../../front/src/tray/connections/connectionForm';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import {TrayController} from '../../front/src/tray/client';
import type {ConnectionTransport, ConnectionView} from '../../front/src/tray/connections/types';
import {makeMockTransport} from './mockTransport';

function view(instance_id: string, title: string): ConnectionView {
  return {
    instance_id, local_id: 'settings',
    payload: {
      group: 'connections', renderer: 'form.v0', title, order: 10,
      query: {id:'read'}, revision_field: 'version',
      fields: [
        {id:'team', label:'Команда', type:'text'},
        {id:'channel', label:'Канал', type:'select', options:[{value:'all', label:'Все'}, {value:'stable', label:'Стабильные'}]},
      ],
      actions:[{id:'apply', title:'Сохранить параметры', command_ref:{local_id:'persist'}, input_fields:['team', 'channel']}],
    },
  };
}
const first = view('release_notes', 'Обновления продукта');
const second = view('shift_board', 'Дежурства');
const catalog = {host_epoch:'epoch-1', catalog_revision:'catalog-1', views:[first,second]};
const original = {version:'r1', team:'Биллинг', channel:'all'};
const saved = {version:'r2', team:'Платформа', channel:'stable'};

async function open(connections: ConnectionTransport, native = false) {
  const mock = makeMockTransport(native ? {connections} : {connections, getSources:async () => ({})});
  const controller = new TrayController(mock.transport);
  const wrapper = mount(SettingsWindow,{props:{controller},attachTo:document.body});
  const button = (label: string) => {
    const match = wrapper.findAll('button').find(node => node.text() === label);
    if (!match) throw Error('Нет кнопки ' + label);
    return match;
  };
  await flushPromises();
  await button('Подключения').trigger('click');
  await flushPromises();
  await button('Подключения').trigger('click');
  await flushPromises();
  return {wrapper,controller,button};
}

describe('формы подключений в штатном окне настроек', () => {
  it('применяет ответ общей оболочки без версии ресурса, когда форма её не запросила', async () => {
    const payload = {...first.payload, revision_field: undefined};
    const apply = vi.fn(async () => ({status: 'known' as const, receipt: {resource_revision: null, result: {team: 'Платформа'}}}));
    const wrapper = mount(defineComponent({
      setup: () => useCabinetForm(payload, {read: async () => original, apply, error: (_, fallback) => fallback}),
      template: '<span/>',
    }));
    try {
      await flushPromises();
      await wrapper.vm.run(payload.actions[0]!);
      expect(apply).toHaveBeenCalledExactlyOnceWith(payload.actions[0], {team: original.team, channel: original.channel}, null);
      expect(wrapper.vm.phase).toBe('ready');
      expect(wrapper.vm.values.team).toBe('Платформа');
    } finally { wrapper.unmount(); }
  });

  it('показывает двух неизвестных поставщиков, сохраняет объявленные поля с ревизией и повторно читает их при открытии', async () => {
    let stored = original;
    const read = vi.fn(async () => stored);
    const apply = vi.fn<ConnectionTransport['apply']>(async () => {
      stored = saved;
      return {status:'known',receipt:{resource_revision:'r2',result:saved}};
    });
    const {wrapper,button} = await open({list:async () => catalog,read,apply});
    try {
      expect(button('Подключения').attributes('aria-selected')).toBe('true');
      expect(button(second.payload.title).attributes('aria-expanded')).toBe('false');
      expect(wrapper.text()).not.toContain('Jira Server / Data Center');
      expect(wrapper.text()).not.toContain('GitLab');
      expect(read).not.toHaveBeenCalled();
      await button(first.payload.title).trigger('click');
      await flushPromises();
      const input = wrapper.get<HTMLInputElement>('.connection-fields input');
      expect(input.element.labels?.[0]?.textContent).toBe('Команда');
      expect(input.element.value).toBe(original.team);
      await input.setValue(saved.team);
      await wrapper.get('select').setValue(saved.channel);
      await button('Сохранить параметры').trigger('click');
      await flushPromises();
      expect(apply).toHaveBeenCalledExactlyOnceWith(
        {host_epoch:catalog.host_epoch,catalog_revision:catalog.catalog_revision,instance_id:first.instance_id,local_id:first.local_id},
        'apply',{team:saved.team,channel:saved.channel},'r1',
      );
      expect(wrapper.text()).toContain('Сохранено');
      await wrapper.get('.connection-fields input').trigger('keydown',{key:'Escape'});
      expect(button(first.payload.title).attributes('aria-expanded')).toBe('false');
      expect(document.activeElement).toBe(button(first.payload.title).element);
      await button('Общее').trigger('click');
      await button('Подключения').trigger('click');
      await flushPromises();
      await button(first.payload.title).trigger('click');
      await flushPromises();
      expect(wrapper.get<HTMLInputElement>('.connection-fields input').element.value).toBe(saved.team);
      expect(wrapper.get<HTMLSelectElement>('.connection-fields select').element.value).toBe(saved.channel);
    } finally { wrapper.unmount(); }
  });

  it.each(['локальная проверка', 'ответ сервера'])('игнорирует позднее чтение и просит открыть изменившийся каталог: %s', async mode => {
    let complete!: (row: typeof original) => void;
    const pending = new Promise<typeof original>(resolve => { complete = resolve; });
    let epoch = 'epoch-1';
    const read = vi.fn<ConnectionTransport['read']>(async target => target.instance_id === first.instance_id ? pending : saved);
    const apply = vi.fn<ConnectionTransport['apply']>(async () => {
      epoch = 'epoch-2';
      if (mode === 'локальная проверка') throw {code: 'stale_host_epoch'};
      return {status: 'blocked', receipt: null, error: 'stale_catalog_revision: catalog changed'};
    });
    const {wrapper,button,controller} = await open({list:async () => ({...catalog,host_epoch:epoch}), read, apply});
    try {
      await button(first.payload.title).trigger('click');
      expect(wrapper.get('.connection-fields input').attributes('disabled')).toBeDefined();
      await button(second.payload.title).trigger('click');
      complete(original);
      await flushPromises();
      expect(wrapper.get<HTMLInputElement>('.connection-fields input').element.value).toBe(saved.team);
      await button('Сохранить параметры').trigger('click');
      await flushPromises();
      expect(wrapper.text()).toContain('Подключения изменились');
      expect(wrapper.find('.connection-fields input').exists()).toBe(false);
      expect(apply).toHaveBeenCalledTimes(1);
      await button(second.payload.title).trigger('click');
      await flushPromises();
      expect(read.mock.lastCall?.[0].host_epoch).toBe('epoch-2');
      await controller.handleEvent('tray://connection',{connected:false});
      await flushPromises();
      expect(wrapper.find('.connection-view').exists()).toBe(false);
      await controller.handleEvent('tray://connection',{connected:true});
      await flushPromises();
      expect(button(first.payload.title).exists()).toBe(true);
    } finally { wrapper.unmount(); }
  });

  it('сохраняет свежий список при запоздавшем ответе и проверяет неопределённую запись только чтением', async () => {
    let finish!: (result: typeof catalog) => void;
    const delayed = new Promise<typeof catalog>(resolve => { finish = resolve; });
    const latest = {...catalog, catalog_revision: 'latest', views: [second]};
    const list = vi.fn<ConnectionTransport['list']>().mockResolvedValueOnce(catalog).mockReturnValueOnce(delayed).mockResolvedValue(latest);
    const read = vi.fn<ConnectionTransport['read']>().mockResolvedValueOnce(original).mockResolvedValue(saved);
    const apply = vi.fn<ConnectionTransport['apply']>().mockResolvedValue({status: 'unknown', receipt: null});
    const {wrapper,button,controller} = await open({list,read,apply});
    try {
      await button('Обновить').trigger('click');
      await controller.handleEvent('tray://sources-changed', {});
      await flushPromises();
      finish(catalog);
      await flushPromises();
      expect(wrapper.text()).not.toContain(first.payload.title);
      await button(second.payload.title).trigger('click');
      await flushPromises();
      expect(read.mock.lastCall?.[0].catalog_revision).toBe('latest');
      await button('Сохранить параметры').trigger('click');
      await flushPromises();
      expect(wrapper.text()).not.toContain('Сохранено');
      expect(button('Сохранить параметры').attributes('disabled')).toBeDefined();
      await button('Обновить настройку').trigger('click');
      await flushPromises();
      expect(wrapper.get<HTMLInputElement>('.connection-fields input').element.value).toBe(saved.team);
      expect(apply).toHaveBeenCalledTimes(1);
    } finally { wrapper.unmount(); }
  });

  it('сохраняет введённое при обновлении той же формы и закрывает её при замене каталога', async () => {
    let version = catalog.catalog_revision;
    const list = vi.fn<ConnectionTransport['list']>(async () => ({...catalog, catalog_revision: version}));
    const apply = vi.fn();
    const {wrapper, button, controller} = await open({list, read: async () => original, apply});
    try {
      await button(first.payload.title).trigger('click');
      await flushPromises();
      await wrapper.get('.connection-fields input').setValue('Новая команда');
      await controller.handleEvent('tray://sources-changed', {});
      await flushPromises();
      expect(wrapper.get<HTMLInputElement>('.connection-fields input').element.value).toBe('Новая команда');
      version = 'updated-catalog';
      await controller.handleEvent('tray://sources-changed', {});
      await flushPromises();
      expect(button(first.payload.title).attributes('aria-expanded')).toBe('false');
      expect(wrapper.text()).toContain('Подключения изменились');
      expect(apply).not.toHaveBeenCalled();
    } finally { wrapper.unmount(); }
  });

  it('сохраняет отдельный канал токенов GitLab, объединяет с формой и оставляет встроенные подключения при недоступности каталога', async () => {
    const list = vi.fn<ConnectionTransport['list']>().mockResolvedValueOnce({...catalog,views:[view('gitlab','GitLab')]}).mockRejectedValue({code:'unavailable'});
    const {wrapper,button} = await open({list,read:vi.fn(),apply:vi.fn()},true);
    try {
      const gitlab = wrapper.findAll('.connection-group').find(group => group.text().includes('Параметры GitLab'))!;
      expect(gitlab.find('input[type=password]').exists()).toBe(true);
      expect(gitlab.find('.connection-view').exists()).toBe(true);
      await button('Обновить').trigger('click');
      await flushPromises();
      expect(wrapper.find('.connection-view').exists()).toBe(false);
      expect(wrapper.find('input[type=password]').exists()).toBe(true);
      expect(wrapper.text()).toContain('Не удалось загрузить подключения');
      expect(wrapper.text()).toContain('Jira Server / Data Center');
    } finally { wrapper.unmount(); }
  });
});
