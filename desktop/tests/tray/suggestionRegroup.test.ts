// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {describe, expect, it} from 'vitest';
import TrayPopover from '../../front/src/tray/TrayPopover.vue';
import {TrayController} from '../../front/src/tray/client';
import type {SuggestionCard} from '../../front/src/tray/types';
import {makeMockTransport} from './mockTransport';

function issue(ref: string): SuggestionCard {
  return {
    suggestion_id: ref, source_kind: 'jira', title: ref + ' Проверка',
    summary: 'Проверить сборку', why_now: 'Ждёт ревью', urgency: 'normal',
    evidence_links: [{label: ref, url: 'https://jira.example/browse/' + ref}],
  };
}

describe('popover suggestion drafts', () => {
  it('opens a fourth result from search, follows its source and preserves the query on return', async () => {
    const mock = makeMockTransport();
    const cards = [1, 2, 3, 4].map(n => ({...issue('PAY-' + n), why_now: 'Причина ' + n}));
    mock.setCards(cards);
    const controller = new TrayController(mock.transport);
    const view = mount(TrayPopover, {props: {controller}, attachTo: document.body});
    try {
      await flushPromises();
      expect(view.get('.tray-section-count').text()).toBe('3 карточки');
      expect(view.find('[data-focus-card="PAY-4"]').exists()).toBe(false);
      window.dispatchEvent(new KeyboardEvent('keydown', {key: 'f', metaKey: true, cancelable: true}));
      await flushPromises();
      const query = view.get<HTMLInputElement>('.tray-library-search input');
      expect(document.activeElement).toBe(query.element);
      await query.setValue('jira PAY-4 сборку');
      expect(view.findAll('.tray-library-row')).toHaveLength(1);
      await query.trigger('keydown', {key: 'Enter'});
      await flushPromises();
      expect(view.get('[data-focus-card="PAY-4"]').attributes('aria-expanded')).toBe('true');
      await view.get('.tray-bar-right button').trigger('click');
      expect(mock.calls).toContainEqual({method: 'openUrl', args: ['https://jira.example/browse/PAY-4']});
      window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
      await flushPromises();
      expect(query.element.value).toBe('jira PAY-4 сборку');
      expect(document.activeElement).toBe(view.get('.tray-library-row').element);
      window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
      await flushPromises();
      expect(view.find('.tray-library').exists()).toBe(false);
    } finally {
      view.unmount();
    }
  });

  it('selects the card requested by the floating widget when the feed arrives after the click', async () => {
    const mock = makeMockTransport();
    const controller = new TrayController(mock.transport);
    const view = mount(TrayPopover, {props: {controller}, attachTo: document.body});
    try {
      await flushPromises();
      await controller.handleEvent('tray://focus-card', 'PAY-2');
      await controller.handleEvent('tray://feed', {cards: [issue('PAY-1'), issue('PAY-2')], total_open: 2});
      await flushPromises();
      const requested = view.get('[data-focus-card="PAY-2"]');
      expect(requested.attributes('aria-current')).toBe('true');
      expect(requested.attributes('aria-expanded')).toBe('true');
      expect(document.activeElement).toBe(requested.element);
    } finally {
      view.unmount();
    }
  });

  it.each(['comment', 'feedback'] as const)('keeps %s and its selection across a single, a cluster and a single', async kind => {
    const first = issue('PAY-12');
    const second = issue('PAY-23');
    const mock = makeMockTransport();
    mock.setCards([first]);
    const controller = new TrayController(mock.transport);
    const view = mount(TrayPopover, {props: {controller}, attachTo: document.body});
    try {
      await flushPromises();
      if (kind === 'comment') {
        await view.get('button[title="Ответить"]').trigger('click');
      } else {
        await view.get('.tray-row-hit').trigger('click');
        await view.findAll('.tray-feedback-row button')[1]!.trigger('click');
      }
      const field = kind === 'comment' ? '.tray-inline-reply textarea' : '.tray-rule-form input';
      const text = 'Оставьте только мои релизы';
      const input = view.get<HTMLInputElement | HTMLTextAreaElement>(field);
      await input.setValue(text);
      input.element.focus();
      input.element.setSelectionRange(2, 8);
      for (const cards of [[second, first], [first]]) {
        await controller.handleEvent('tray://feed', {cards, presence_state: 'attention'});
        await flushPromises();
        expect(view.find('.tray-cluster').exists()).toBe(cards.length === 2);
        const restored = view.get<HTMLInputElement | HTMLTextAreaElement>(field).element;
        expect(restored.value).toBe(text);
        expect(document.activeElement).toBe(restored);
        expect([restored.selectionStart, restored.selectionEnd]).toEqual([2, 8]);
      }
      const form = kind === 'comment' ? '.tray-inline-reply' : '.tray-rule-form';
      await view.get(form).trigger('submit');
      await flushPromises();
      expect(view.find(field).exists()).toBe(false);
      if (kind === 'comment') {
        expect(mock.calls).toContainEqual({method: 'actionGate', args: [expect.objectContaining({target: first.suggestion_id, body: text})]});
        await view.get('.tray-draft-card .tray-sheet-actions button').trigger('click');
        await flushPromises();
        await view.get('button[title="Ответить"]').trigger('click');
        expect(view.get<HTMLTextAreaElement>(field).element.value).toBe('');
      } else {
        expect(mock.calls.find(c => c.method === 'sendFeedback')?.args).toEqual([first.suggestion_id, 'noise', text]);
      }
    } finally {
      view.unmount();
    }
  });

  it('shares feedback between the menu and the card and clears an explicitly cancelled rule', async () => {
    const card = issue('PAY-12');
    const mock = makeMockTransport();
    mock.setCards([card]);
    const controller = new TrayController(mock.transport);
    const view = mount(TrayPopover, {props: {controller}, attachTo: document.body});
    try {
      await flushPromises();
      const menu = () => view.get('button[aria-controls="tray-actions-menu"]').trigger('click');
      await menu();
      const feedback = view.findAll('[role="menuitem"]').find(button => button.text().includes('Настроить показ'))!;
      await feedback.trigger('click');
      const input = view.get<HTMLInputElement>('.tray-rule-form input');
      expect(document.activeElement).toBe(input.element);
      expect(view.get<HTMLButtonElement>('.tray-rule-form button[type="submit"]').element.disabled).toBe(true);
      await input.setValue('Только релизы');
      await view.get('.tray-rule-form button[type="button"]').trigger('click');
      const trigger = view.get('button[data-editor-trigger="feedback"]');
      expect(document.activeElement).toBe(trigger.element);
      await trigger.trigger('click');
      expect(view.get<HTMLInputElement>('.tray-rule-form input').element.value).toBe('');
      await view.get('.tray-rule-form button[type="button"]').trigger('click');
      await menu();
      await view.findAll('[role="menuitem"]').find(button => button.text().includes('Пригодилось'))!.trigger('click');
      await flushPromises();
      const mark = view.get('.tray-feedback-row button[aria-disabled="true"]');
      expect(mark.text()).toBe('Пригодилось');
      await mark.trigger('click');
      await flushPromises();
      expect(mock.calls.filter(call => call.method === 'sendFeedback')).toEqual([
        {method: 'sendFeedback', args: [card.suggestion_id, 'useful', undefined]},
      ]);
    } finally {
      view.unmount();
    }
  });

  it('counts signals by source and discloses how many cluster members fit', async () => {
    const mock = makeMockTransport();
    const cards = Array.from({length: 8}, (_, n) => issue('PAY-' + (n + 1)));
    mock.setCards(cards);
    const controller = new TrayController(mock.transport);
    const view = mount(TrayPopover, {props: {controller}});
    try {
      await flushPromises();
      const count = () => view.get('.tray-cluster-head .tray-age').text();
      expect(count()).toBe('5 из 8');
      await controller.handleEvent('tray://feed', {cards: cards.slice(0, 5), presence_state: 'attention'});
      await flushPromises();
      expect(count()).toBe('5 задач');
      const messages = cards.slice(0, 2).map(card => ({...card, source_kind: 'gitlab'}));
      await controller.handleEvent('tray://feed', {cards: messages, presence_state: 'attention'});
      await flushPromises();
      expect(count()).toBe('2 сигнала');
    } finally {
      view.unmount();
    }
  });
});
