// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {describe, expect, it, vi} from 'vitest';
import TelegramChats from '../../front/src/tray/sources/TelegramChats.vue';
import type {TelegramSaveInput, TelegramSourceStatus} from '../../front/src/tray/types';

const source: TelegramSourceStatus = {
  managed: true,
  configured: true,
  settings_revision: 's2',
  allowed_chats: [
    {chat_id: '-100123', title: 'Команда', mode: 'digest'},
    {chat_id: '-100124', title: 'Команда', mode: 'digest'},
  ],
};

describe('Telegram chat settings', () => {
  it('stages by stable ID and applies a failed edit only after a confirmed retry', async () => {
    const save = vi.fn(async (input: TelegramSaveInput) => ({...source, ...input, settings_revision: 's3'}))
      .mockRejectedValueOnce(new Error('Нет связи'));
    const view = mount(TelegramChats, {props: {source, save}});
    await view.get('select[aria-label="Режим -100124"]').setValue('urgent');
    await view.get('button[aria-label="Убрать -100123"]').trigger('click');
    await view.get('fieldset > button').trigger('click');
    await view.get('input').setValue('SerafimaTeam');
    await view.get('form').trigger('submit');
    expect(save).not.toHaveBeenCalled();

    const button = () => view.findAll('button').find(node => node.text() === 'Сохранить список')!;
    await button().trigger('click');
    await flushPromises();
    expect(view.get('[role="status"]').text()).toContain('Не удалось подтвердить сохранение');
    await button().trigger('click');
    await flushPromises();
    const input = {
      settings_revision: 's2',
      allowed_chats: [
        {chat_id: '-100124', title: 'Команда', mode: 'urgent'},
        {chat_id: '@serafimateam', mode: 'digest'},
      ],
    };
    expect(save.mock.calls.map(call => call[0])).toEqual([input, input]);
    expect(view.get('[role="status"]').text()).toBe('Список чатов сохранён');
    view.unmount();
  });

  it('закрывает по Escape сначала ввод, затем черновик без сохранения', async () => {
    const save = vi.fn();
    const view = mount(TelegramChats, {props: {source, save}, attachTo: document.body});
    await view.get('select[aria-label="Режим -100124"]').setValue('urgent');
    await view.get('fieldset > button').trigger('click');
    await view.get('input').setValue('team');
    await view.get('input').trigger('keydown', {key: 'Escape'});
    expect(view.find('form').exists()).toBe(false);
    expect(view.get<HTMLSelectElement>('select[aria-label="Режим -100124"]').element.value).toBe('urgent');
    await view.get('select').trigger('keydown', {key: 'Escape'});
    expect(view.get<HTMLSelectElement>('select[aria-label="Режим -100124"]').element.value).toBe('digest');
    expect(save).not.toHaveBeenCalled();
    view.unmount();
  });

  it('preserves an uncommitted edit across a concurrent revision and reloads only on request', async () => {
    const save = vi.fn();
    const view = mount(TelegramChats, {props: {source, save}});
    await view.get('select[aria-label="Режим -100124"]').setValue('urgent');
    await view.setProps({source: {...source, settings_revision: 's3', allowed_chats: source.allowed_chats.slice(0, 1)}});
    expect(view.get<HTMLSelectElement>('select[aria-label="Режим -100124"]').element.value).toBe('urgent');
    expect(view.get('[role="status"]').text()).toContain('список изменился');
    const saveButton = view.findAll('button').find(node => node.text() === 'Сохранить список')!;
    expect(saveButton.attributes('disabled')).toBeDefined();
    await view.findAll('button').find(node => node.text() === 'Загрузить актуальный список')!.trigger('click');
    expect(view.findAll('select')).toHaveLength(1);
    expect(save).not.toHaveBeenCalled();
    view.unmount();
  });
});
