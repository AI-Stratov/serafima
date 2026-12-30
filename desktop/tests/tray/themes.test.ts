// @vitest-environment happy-dom
import {describe, expect, it} from 'vitest';
import {applyDocumentThemeConfig} from '../../front/src/tray/themes';
import {groupSuggestionsForPopover} from '../../front/src/tray/suggestionPresentation';
import type {SuggestionCard, ThemeCatalogResponse} from '../../front/src/tray/types';

function makeCard(overrides: Partial<SuggestionCard>): SuggestionCard {
  return {
    suggestion_id: overrides.suggestion_id ?? 's-1',
    title: overrides.title ?? 'SIG-1: Задача',
    summary: overrides.summary ?? 'Описание задачи',
    why_now: overrides.why_now ?? 'без обновления > 3 дн.',
    urgency: overrides.urgency ?? 'normal',
    source_kind: overrides.source_kind ?? 'jira',
    project_key: overrides.project_key ?? 'sig',
    ...overrides,
  };
}

describe('theme engine', () => {
  it('applies surface attributes, custom tokens, and cleans up on reset to default', () => {
    const catalog: ThemeCatalogResponse = {
      host_os: 'macos',
      themes_dir: '/tmp/themes',
      omarchy: {
        theme_name: 'tokyo-night',
        detected: true,
        appearance: 'dark',
        preview_swatches: ['#1a1b26', '#24283b', '#7aa2f7', '#c0caf5'],
        tokens: {
          solid: '#1a1b26',
          cta: '#7aa2f7',
          ink: '#c0caf5',
        },
      },
      custom_themes: [
        {
          id: 'acme-pack',
          name: 'Acme',
          font_sans: 'Commissioner, sans-serif',
          readonly: false,
          preview_swatches: ['#f4f5fb', '#0f53aa'],
          light: {
            solid: '#f4f5fb',
            cta: '#0f53aa',
            ink: '#001d41',
            danger: 'bad; background: url(https://evil)',
          },
          dark: {
            solid: '#000e20',
            cta: '#2377c7',
            ink: '#f4f5fb',
          },
        },
      ],
    };

    applyDocumentThemeConfig(
      {theme: 'light', theme_surface: 'omarchy', theme_palette: 'custom:acme-pack'},
      catalog,
    );
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(document.documentElement.getAttribute('data-surface')).toBe('omarchy');
    expect(document.documentElement.style.getPropertyValue('--solid')).toBe('#f4f5fb');
    expect(document.documentElement.style.getPropertyValue('--cta')).toBe('#0f53aa');
    expect(document.documentElement.style.getPropertyValue('--font-sans')).toBe('Commissioner, sans-serif');
    expect(document.documentElement.style.getPropertyValue('--danger')).toBe('');

    applyDocumentThemeConfig(
      {theme: 'auto', theme_surface: 'auto', theme_palette: 'omarchy-live'},
      catalog,
    );
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(document.documentElement.getAttribute('data-surface')).toBe('macos');
    expect(document.documentElement.style.getPropertyValue('--cta')).toBe('#7aa2f7');

    applyDocumentThemeConfig(
      {theme: 'dark', theme_surface: 'windows', theme_palette: 'default'},
      catalog,
    );
    expect(document.documentElement.getAttribute('data-surface')).toBe('windows');
    expect(document.documentElement.style.getPropertyValue('--cta')).toBe('');
    expect(document.documentElement.style.getPropertyValue('--font-sans')).toBe('');
  });

  it('clusters same-source same-reason cards while keeping distinct sources separate', () => {
    const grouped = groupSuggestionsForPopover([
      makeCard({suggestion_id: 'j1', source_kind: 'jira', why_now: 'без движения > 3 дн.', title: 'SIG-1706: Первая'}),
      makeCard({suggestion_id: 'j2', source_kind: 'jira', why_now: 'без движения > 3 дн.', title: 'SIG-1678: Вторая'}),
      makeCard({suggestion_id: 'g1', source_kind: 'gitlab', why_now: 'ждёт ревью', title: '!482: MR'}),
      makeCard({suggestion_id: 'c1', source_kind: 'caldav', why_now: 'через 10 мин', title: 'Синк Q4'}),
    ]);
    expect(grouped).toHaveLength(3);
    expect(grouped[0]?.kind).toBe('cluster');
    if (grouped[0]?.kind === 'cluster') {
      expect(grouped[0].cards.map(c => c.suggestion_id)).toEqual(['j1', 'j2']);
    }
    expect(grouped[1]?.kind).toBe('single');
    expect(grouped[2]?.kind).toBe('single');
  });
});
