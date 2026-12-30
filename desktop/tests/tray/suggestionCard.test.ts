// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {describe, expect, it, vi} from 'vitest';
import SuggestionCard from '../../front/src/tray/SuggestionCard.vue';
import type {SuggestionCard as Card} from '../../front/src/tray/types';

const telegram: Card = {
  suggestion_id: 'message-2', source_kind: 'telegram', title: 'Telegram [Atlas]: Анна',
  summary: 'Сборка готова', why_now: 'Нужен ответ', urgency: 'urgent',
  evidence_links: [{label: 'Atlas #2', url: 'telegram://chat/atlas/msg/2'}],
};

describe('suggestion interactions', () => {
  it('shows a Telegram signal without offering to open a ledger-only reference', async () => {
    const view = mount(SuggestionCard, {props: {card: telegram}});
    expect(view.find('.tray-card-context').text()).toBe('Atlas');
    expect(view.find('.tray-card-title').text()).toBe('Нужен ответ');
    expect(view.text()).toContain('Сборка готова');
    expect(view.text()).not.toContain('Открыть в Telegram');
    await view.setProps({card: {...telegram, evidence_links: [{label: 'Atlas #2', url: 'https://t.me/atlas/2'}]}});
    await view.find('.tray-quick-dock button[aria-label="Открыть в Telegram"]').trigger('click');
    expect(view.emitted('openUrl')).toEqual([['https://t.me/atlas/2']]);
    view.unmount();
  });

  it('reveals feedback controls on expand, keeps draft after failure, and folds after confirmation', async () => {
    const saveFeedback = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const view = mount(SuggestionCard, {props: {card: telegram, saveFeedback}});
    expect(view.findAll('.tray-feedback-row')).toHaveLength(0);
    await view.find('.tray-row-hit').trigger('click');
    const miss = view.findAll('button').find(b => b.text() === 'Настроить показ…')!;
    await miss.trigger('click');
    const input = view.find('.tray-rule-form input');
    await input.setValue('Учитывай только упоминания');
    await view.find('form').trigger('submit');
    await flushPromises();
    expect((input.element as HTMLInputElement).value).toBe('Учитывай только упоминания');
    expect(view.find('.tray-card-reopen').exists()).toBe(false);
    await view.find('form').trigger('submit');
    await flushPromises();
    expect(saveFeedback).toHaveBeenLastCalledWith('message-2', 'noise', 'Учитывай только упоминания');
    await view.find('.tray-card-reopen button').trigger('click');
    expect(view.find('.tray-card-reopen').exists()).toBe(false);
    expect(view.find('.tray-card-title').text()).toBe('Нужен ответ');
    view.unmount();
  });

  it('shows the calendar meeting time and people received from the provider', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-29T12:28:00Z'));
    const card: Card = {...telegram, source_kind: 'calendar', title: 'Обзор релиза',
      why_now: 'Скоро встреча', summary: 'План на неделю',
      evidence_links: [{label: 'Календарь', url: 'https://calendar.example.org/dav/team/'}],
      meeting: {starts_at: '2026-11-29T12:30:00Z', attendees: ['Анна', 'Илья']}};
    const view = mount(SuggestionCard, {props: {card, visible: true}});
    try {
      expect(view.get('time').text()).toContain('Через 2 мин');
      expect(view.text()).toContain('Анна');
      expect(view.text()).toContain('Илья');
      expect(view.find('button[aria-label="Открыть календарь"]').exists()).toBe(true);
    } finally {
      view.unmount();
      vi.useRealTimers();
    }
  });

  it('stops the meeting clock while hidden and catches up when shown', async () => {
    vi.useFakeTimers();
    const start = '2026-11-29T12:30:00Z';
    vi.setSystemTime(new Date('2026-11-29T12:28:00Z'));
    const card = {...telegram, source_kind: 'caldav', title: 'Обзор релиза',
      why_now: start, summary: 'Участники: Анна, Илья\nПроверить сборку.\nУточнить откат.'};
    const view = mount(SuggestionCard, {props: {card, visible: true}});
    try {
      expect(view.find('time').text()).toContain('Через 2 мин');
      expect(view.find('.tray-card-summary').text()).toBe('Проверить сборку.\nУточнить откат.');
      expect(view.text()).toContain('Анна, Илья');
      await view.setProps({visible: false});
      expect(vi.getTimerCount()).toBe(0);
      await vi.advanceTimersByTimeAsync(120_000);
      await view.setProps({visible: true});
      expect(view.find('time').text()).toContain('Началась');
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      view.unmount();
      vi.useRealTimers();
    }
  });
});
