// @vitest-environment happy-dom
import {flushPromises, mount} from '@vue/test-utils';
import {afterEach, describe, expect, it, vi} from 'vitest';
import {initialTrayState, TrayController} from '../../front/src/tray/client';
import TrayGeneralSettings from '../../front/src/tray/TrayGeneralSettings.vue';
import SettingsWindow from '../../front/src/tray/SettingsWindow.vue';
import WidgetView from '../../front/src/tray/WidgetView.vue';
import {applyDocumentThemeConfig} from '../../front/src/tray/themes';
import type {CustomThemePack, ThemeCatalogResponse} from '../../front/src/tray/types';
import {makeMockTransport} from './mockTransport';

const summer: CustomThemePack = {
  id: 'summer', name: 'Summer', readonly: false,
  light: {ink: '#193c18'}, dark: {ink: '#e5f0cf'}, preview_swatches: [],
};

function catalog(packs: CustomThemePack[] = [summer], detected = false): ThemeCatalogResponse {
  return {
    host_os: 'linux', themes_dir: '/tmp/themes', custom_themes: packs,
    omarchy: {detected, appearance: 'dark', tokens: {solid: '#252525'}, preview_swatches: ['#252525']},
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => {resolve = done;});
  return {promise, resolve};
}

afterEach(() => {
  vi.unstubAllGlobals();
  applyDocumentThemeConfig('auto');
});

describe('обновление тем трея', () => {
  it.each([true, false])('импорт меняет только палитру при сохранённом автозапуске %s', async autostart => {
    const savePrefs = vi.fn();
    const mock = makeMockTransport({savePrefs, listThemes: async () => catalog(), importTheme: async () => summer});
    const tray = new TrayController(mock.transport);
    tray.state.prefs.autostart = autostart;
    tray.state.autostartEnabled = !autostart;
    expect(await tray.importTheme('{}')).toBe(true);
    expect(savePrefs).not.toHaveBeenCalled();
    expect(tray.state.autostartEnabled).toBe(!autostart);
    expect(tray.state.prefs.theme_palette).toBe('custom:summer');
    tray.dispose();
  });

  it('показывает причину ошибки импорта и снимает её после успешного повтора', async () => {
    const importTheme = vi.fn().mockRejectedValueOnce({code: 'invalid_theme_json'}).mockResolvedValue(summer);
    const tray = new TrayController(makeMockTransport({importTheme, listThemes: async () => catalog()}).transport);
    expect(await tray.importTheme('{')).toBe(false);
    expect(tray.state.error).toMatch(/JSON/);
    expect(await tray.importTheme('{}')).toBe(true);
    expect(tray.state.error).toBeNull();
    tray.dispose();
  });

  it.each([
    ['theme_duplicate_id', /одинаковым id/],
    ['theme_catalog_unreadable', /права доступа/],
  ] as const)('при отказе удалить тему сохраняет выбор и объясняет причину %s', async (code, reason) => {
    const deleteTheme = vi.fn().mockRejectedValue({code});
    const tray = new TrayController(makeMockTransport({deleteTheme}).transport);
    tray.state.prefs.theme_palette = 'custom:summer';
    expect(await tray.deleteTheme('summer')).toBe(false);
    expect(tray.state.prefs.theme_palette).toBe('custom:summer');
    expect(tray.state.error).toMatch(reason);
    tray.dispose();
  });

  it('ручное обновление запрашивает рассылку, а запоздалое начальное чтение сохраняет свежий каталог', async () => {
    const old = deferred<ThemeCatalogResponse>();
    const listThemes = vi.fn().mockResolvedValueOnce(catalog()).mockImplementationOnce(() => old.promise);
    const tray = new TrayController(makeMockTransport({listThemes}).transport);
    const view = mount(SettingsWindow, {props: {controller: tray, initialTab: 'general'}});
    try {
      await flushPromises();
      await view.findAll('button').find(button => button.text() === 'Обновить')!.trigger('click');
      expect(listThemes.mock.calls[1]).toEqual([true]);
      const fresh = catalog([]);
      await tray.handleEvent('tray://themes', fresh);
      old.resolve(catalog());
      await flushPromises();
      expect(tray.state.themeCatalog).toEqual(fresh);
    } finally {view.unmount();}
  });

  it('начальный снимок контроллера не перекрывает более свежий выбор палитры', async () => {
    const original = await makeMockTransport().transport.getState();
    const state = deferred<typeof original>();
    const tray = new TrayController(makeMockTransport({getState: () => state.promise}).transport);
    const reading = tray.refreshState();
    await tray.handleEvent('tray://prefs', {...original.prefs, theme_palette: 'custom:summer'});
    state.resolve(original);
    await reading;
    expect(tray.state.prefs.theme_palette).toBe('custom:summer');
    tray.dispose();
  });

  it('запоздалый ответ удаления сохраняет заново импортированную палитру', async () => {
    const deletion = deferred<ThemeCatalogResponse>();
    const tray = new TrayController(makeMockTransport({deleteTheme: () => deletion.promise}).transport);
    tray.state.prefs.theme_palette = 'custom:summer';
    const removing = tray.deleteTheme('summer');
    await tray.handleEvent('tray://prefs', {...tray.state.prefs, theme_palette: 'default'});
    await tray.handleEvent('tray://themes', catalog());
    await tray.handleEvent('tray://prefs', {...tray.state.prefs, theme_palette: 'custom:summer'});
    deletion.resolve(catalog([]));
    await removing;
    expect(tray.state.prefs.theme_palette).toBe('custom:summer');
    expect(tray.state.themeCatalog?.custom_themes).toEqual([summer]);
    tray.dispose();
  });

  it.each([true, false])('смена оформления при сохранённом автозапуске %s передаёт только тему', async autostart => {
    const {prefs, hotkey} = initialTrayState();
    const savePrefs = vi.fn(async () => true);
    const view = mount(TrayGeneralSettings, {props: {
      prefs: {...prefs, autostart, mic_device: 'USB Mic', theme_palette: 'custom:missing'},
      hotkey, autostartEnabled: !autostart, quietUntil: null, savePrefs, themeCatalog: catalog(),
    }});
    try {
      expect(savePrefs).not.toHaveBeenCalled();
      await view.get('input[name="appearance"][value="dark"]').setValue(true);
      await flushPromises();
      expect(savePrefs.mock.calls).toEqual([[{theme: 'dark'}]]);
    } finally {view.unmount();}
  });

  it('удаление палитры сохраняет черновик звука без перезаписи настроек оформления', async () => {
    const {prefs, hotkey} = initialTrayState();
    const savePrefs = vi.fn(async () => true);
    const view = mount(TrayGeneralSettings, {
      props: {
        prefs, hotkey, autostartEnabled: false, quietUntil: null, savePrefs, themeCatalog: catalog(),
      }
    });
    try {
      const selected = () => view.get<HTMLInputElement>('input[name="tray-palette"]:checked').element.value;
      const sound = view.findAll('label').find(label => label.text().includes('Короткий звук'))!.get<HTMLInputElement>('input');
      await sound.setValue(true);
      await view.get('input[value="custom:summer"]').setValue(true);
      await flushPromises();
      expect(savePrefs).toHaveBeenLastCalledWith({theme_palette: 'custom:summer'});
      await view.setProps({prefs: {...prefs, theme_palette: 'custom:summer'}});
      await view.setProps({themeCatalog: catalog([])});
      expect(selected()).toBe('default');
      expect(view.find('input[value="omarchy-live"]').exists()).toBe(false);
      expect(sound.element.checked).toBe(true);
      await view.get('form').trigger('submit');
      expect(savePrefs).toHaveBeenLastCalledWith({sound_enabled: true});
      await view.setProps({prefs: {...prefs, theme_palette: 'omarchy-live'}});
      expect(view.text()).toMatch(/Omarchy.*недоступна/);
    } finally {view.unmount();}
  });

  it('удаление выбранного варианта сбрасывает поле, сохраняя остальные правки', async () => {
    const {prefs, hotkey} = initialTrayState();
    const savePrefs = vi.fn(async () => true);
    const view = mount(TrayGeneralSettings, {
      props: {
        prefs, hotkey, autostartEnabled: false, quietUntil: null, savePrefs, themeCatalog: catalog(),
      }
    });
    try {
      const selected = () => view.get<HTMLInputElement>('input[name="tray-palette"]:checked').element.value;
      await view.get('input[value="custom:summer"]').setValue(true);
      await view.setProps({section: 'voice'});
      await view.get('input[type=text]').setValue('Alt+K');
      await view.setProps({section: 'general', themeCatalog: catalog([])});
      expect(selected()).toBe('default');
      expect(view.find('input[value="omarchy-live"]').exists()).toBe(false);
      await view.setProps({section: 'voice'});
      await view.get('form').trigger('submit');
      expect(savePrefs).toHaveBeenCalledWith({hotkey: 'Alt+K'});
      await view.setProps({section: 'general', prefs: {...prefs, theme_palette: 'omarchy-live'}});
      expect(view.text()).toMatch(/Omarchy.*недоступна/);
    } finally {view.unmount();}
  });

  it('повторная смена материала сохраняет палитру и незаписанную правку хоткея', async () => {
    const state = initialTrayState();
    const prefs = {...state.prefs, theme_surface: 'macos' as const, theme_palette: 'custom:summer'};
    const savePrefs = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    const view = mount(TrayGeneralSettings, {
      props: {prefs, hotkey: state.hotkey, autostartEnabled: false, quietUntil: null, section: 'voice', savePrefs, themeCatalog: catalog()},
    });
    try {
      await view.get('input[type=text]').setValue('Alt+K');
      await view.setProps({section: 'general'});
      const selectedMaterial = () => view.get<HTMLInputElement>('input[name="panel-material"]:checked').element.value;
      await view.get('input[value="matte"]').setValue(true);
      await flushPromises();
      expect(selectedMaterial()).toBe('glass');
      await view.get('input[value="matte"]').setValue(true);
      await view.setProps({prefs: {...prefs, theme_material: 'matte'}});
      expect(selectedMaterial()).toBe('matte');
      expect(savePrefs).toHaveBeenCalledTimes(2);
      expect(savePrefs).toHaveBeenLastCalledWith({theme_material: 'matte'});
      await view.setProps({section: 'voice'});
      expect(view.get<HTMLInputElement>('input[type=text]').element.value).toBe('Alt+K');
    } finally {view.unmount();}
  });

  it.each(['light', 'dark'] as const)('явный режим %s и его цвета совпадают, даже если снимок Omarchy другого режима', mode => {
    const available = catalog([], true);
    const other = mode === 'light' ? 'dark' : 'light';
    available.omarchy.appearance = other;
    applyDocumentThemeConfig({theme: mode, theme_palette: 'omarchy-live'}, available);
    const root = document.documentElement;
    expect(root.dataset.theme).toBe(mode);
    expect(root.style.getPropertyValue('--solid')).toBe('');
    expect(root.dataset.palette).toBe('default');
    applyDocumentThemeConfig({theme: 'auto', theme_palette: 'omarchy-live'}, available);
    expect(root.dataset.theme).toBe(other);
    expect(root.style.getPropertyValue('--solid')).toBe('#252525');
    applyDocumentThemeConfig({theme: other, theme_palette: 'omarchy-live'}, available);
    expect(root.dataset.palette).toBe('omarchy-live');
  });

  it.each([false, true])('виджет применяет настройки, полученные до начального каталога, с обновлением каталога %s', async updated => {
    const initialCatalog = deferred<ThemeCatalogResponse>();
    const listeners = new Map<string, (event: {payload: unknown}) => void>();
    const getState = makeMockTransport().transport.getState;
    vi.stubGlobal('__TAURI__', {
      core: {
        invoke: async (command: string) => {
          if (command === 'ui_tray_state') return getState();
          if (command === 'ui_tray_themes_list') return initialCatalog.promise;
          return {};
        }
      },
      event: {
        listen: async (name: string, fn: (event: {payload: unknown}) => void) => {
          listeners.set(name, fn);
          return () => listeners.delete(name);
        }
      },
    });
    const view = mount(WidgetView);
    try {
      await flushPromises();
      listeners.get('tray://prefs')!({payload: {theme: 'light', theme_palette: 'custom:summer'}});
      expect(listeners.has('tray://themes')).toBe(true);
      if (updated) listeners.get('tray://themes')!({payload: catalog()});
      initialCatalog.resolve(catalog(updated ? [] : [summer]));
      await flushPromises();
      expect(document.documentElement.style.getPropertyValue('--ink')).toBe(summer.light.ink);
    } finally {view.unmount();}
  });
});
