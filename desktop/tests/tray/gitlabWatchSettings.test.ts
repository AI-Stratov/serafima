// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {afterEach, describe, expect, it, vi} from 'vitest';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import {TrayController} from '../../front/src/tray/client';
import {createTauriTrayTransport} from '../../front/src/tray/tauriTransport';
import type {GitLabWatchState} from '../../front/src/tray/types';
import {makeMockTransport} from './mockTransport';
import {makeSources} from './sourcesFixture';

const baseUrl = 'https://git.example';
const urls = [baseUrl + '/team/one', baseUrl + '/team/two'];
const projects = urls.map(url => ({instance_url: baseUrl, path_with_namespace: url.slice(baseUrl.length + 1)}));
const assignment = {inbox_id: 'a'.repeat(64), title: 'Проверить миграцию', mr_url: baseUrl + '/other/repo/-/merge_requests/9', revision_sha256: 'b'.repeat(64)};
const gitlabSettings = {
  instance_id: 'gitlab', local_id: 'settings', payload: {
    group: 'connections', title: 'GitLab', renderer: 'form.v0', order: 100,
    query: {id: 'settings'}, revision_field: 'resource_revision',
    fields: [{id: 'review_deadline_seconds', label: 'Время новых анализов MR', type: 'select', options: [{value: '60', label: '1 минута'}]}],
    actions: [{id: 'apply', title: 'Сохранить', command_ref: {local_id: 'set_review_deadline'}, input_fields: ['review_deadline_seconds']}],
  },
};

afterEach(() => vi.unstubAllGlobals());

describe('GitLab Watch в окне настроек', () => {
  it('находит GitLab в каталоге, сохраняет два проекта, подтверждает одну ревизию и восстанавливает наблюдение', async () => {
    const sources = makeSources();
    const source = sources.gitlab;
    let watch: GitLabWatchState = {...source.watch, projects: [], resource_revision: 'gw5', awaiting_confirmation: []};
    const scope = {urls, discover_account: true, auto_publish: true};
    const paused = {urls: [], discover_account: false, auto_publish: false};
    const response = () => ({...source, watch: structuredClone(watch)});
    const invoke = vi.fn(async (command: string, args?: Record<string, unknown>) => {
      switch (command) {
        case 'ui_tray_connections_list':
          return {host_epoch: 'epoch', catalog_revision: 'catalog', views: [gitlabSettings]};
        case 'ui_tray_connection_read':
          return {resource_revision: 's1', review_deadline_seconds: '60'};
        case 'ui_tray_sources_status':
          return {gitlab: response()};
        case 'ui_tray_gitlab_watch': {
          expect(args?.expectedRevision).toBe(watch.resource_revision);
          const enabled = args?.enabled === true;
          expect(args?.scope).toEqual(enabled ? scope : paused);
          const nextRevision = {gw5: 'gw6', gw6: 'gw7', gw7: 'gw8'}[watch.resource_revision as 'gw5' | 'gw6' | 'gw7'];
          watch = {...watch, enabled, projects, discover_account: true, auto_publish: true,
            resource_revision: nextRevision, awaiting_confirmation: watch.resource_revision === 'gw5' ? [assignment] : []};
          return response();
        }
        case 'ui_tray_gitlab_confirm':
          expect(args).toEqual({inboxId: assignment.inbox_id, expectedRevision: 'gw6'});
          watch = {...watch, awaiting_confirmation: []};
          return {status: 'done'};
        default:
          throw Error('Неожиданный вызов ' + command);
      }
    });
    vi.stubGlobal('__TAURI__', {core: {invoke}});
    const native = createTauriTrayTransport();
    const mock = makeMockTransport({connections: native.connections, getSources: native.getSources,
      configureGitLabWatch: native.configureGitLabWatch, confirmGitLabReview: native.confirmGitLabReview});
    const wrapper = mount(SettingsWindow, {props: {controller: new TrayController(mock.transport)}, attachTo: document.body});
    const button = (text: string) => {
      const found = wrapper.findAll('button').find(node => node.text() === text);
      if (!found) throw Error('Не найдена кнопка ' + text);
      return found;
    };
    const checkbox = (text: string) => {
      const found = wrapper.findAll('label').find(node => node.text().includes(text));
      if (!found) throw Error('Не найден параметр ' + text);
      return found.get<HTMLInputElement>('input[type=checkbox]');
    };
    const save = async () => {
      await button('Сохранить наблюдение').trigger('click');
      await flushPromises();
    };
    try {
      await flushPromises();
      await button('Подключения').trigger('click');
      await flushPromises();
      await button('Параметры GitLab').trigger('click');
      await flushPromises();
      expect(wrapper.text()).toContain('Время новых анализов MR');
      await checkbox('Следить за входящими').setValue(true);
      await wrapper.get('textarea').setValue(urls.join('\n'));
      await checkbox('Искать мои MR').setValue(true);
      expect(checkbox('Публиковать ревью').element.checked).toBe(false);
      await checkbox('Публиковать ревью').setValue(true);
      await save();
      expect(wrapper.text()).toContain(assignment.title);
      expect(wrapper.text()).toContain(assignment.mr_url);
      expect(wrapper.text()).toContain(assignment.revision_sha256.slice(0, 8));
      expect(invoke.mock.calls.some(([cmd]) => cmd === 'ui_tray_gitlab_confirm')).toBe(false);
      await button('Проверить и опубликовать ревью').trigger('click');
      await flushPromises();
      expect(wrapper.text()).not.toContain(assignment.title);
      await checkbox('Следить за входящими').setValue(false);
      await save();
      expect(checkbox('Следить за входящими').element.checked).toBe(false);
      expect(wrapper.get<HTMLTextAreaElement>('textarea').element.value).toBe(urls.join('\n'));
      await checkbox('Следить за входящими').setValue(true);
      await save();
      expect(watch.resource_revision).toBe('gw8');
      expect(invoke.mock.calls.filter(([cmd]) => cmd === 'ui_tray_gitlab_confirm')).toHaveLength(1);
      expect(invoke.mock.calls.filter(([cmd]) => cmd === 'ui_tray_gitlab_watch')).toHaveLength(3);
    } finally {
      wrapper.unmount();
    }
  });
});
