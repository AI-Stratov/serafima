import type {
  CustomThemePack,
  ThemeCatalogResponse,
  ThemeModeTokens,
  ThemePreference,
  ThemeSurface,
  TrayPrefs,
} from './types';

const APPLIED_VAR_KEY = '__serafimaThemeVars';

const TOKEN_CSS_VAR_MAP: Record<keyof ThemeModeTokens, string> = {
  glass: '--glass',
  widget_glass: '--widget-glass',
  solid: '--solid',
  ink: '--ink',
  sub: '--sub',
  meta: '--meta',
  hair: '--hair',
  soft_line: '--soft-line',
  wash: '--wash',
  hover: '--hover',
  selected: '--selected',
  paper: '--paper',
  base: '--base',
  dock: '--dock',
  key: '--key',
  rim: '--rim',
  card_edge: '--card-edge',
  cta: '--cta',
  on_cta: '--on-cta',
  link: '--link',
  amber: '--amber',
  focus: '--focus',
  gitlab: '--gitlab',
  jira: '--jira',
  calendar: '--calendar',
  sentry: '--sentry',
  telegram: '--telegram',
  confluence: '--confluence',
  mail: '--mail',
  danger: '--danger',
  orb_light: '--orb-light',
  orb_mid: '--orb-mid',
  orb_deep: '--orb-deep',
  orb_line: '--orb-line',
  shadow: '--shadow',
};

function isSafeCssValue(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 160) return false;
  if (/[;{}<>\\\r\n]/.test(trimmed)) return false;
  const lower = trimmed.toLowerCase();
  return (
    !lower.includes('url(') &&
    !lower.includes('expression(') &&
    !lower.includes('@import') &&
    !lower.includes('javascript:') &&
    !lower.includes('data:')
  );
}

export function systemDarkPreference(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: dark)').matches
  );
}

export function detectBrowserHostSurface(): Exclude<ThemeSurface, 'auto'> {
  if (typeof navigator === 'undefined') return 'macos';
  const hint = `${navigator.platform ?? ''} ${navigator.userAgent ?? ''}`.toLowerCase();
  if (hint.includes('win')) return 'windows';
  if (hint.includes('linux')) return 'linux';
  return 'macos';
}

export function resolveSurface(
  surface: ThemeSurface | undefined,
  catalog: ThemeCatalogResponse | null,
): Exclude<ThemeSurface, 'auto'> {
  if (surface && surface !== 'auto') {
    return surface;
  }
  if (catalog?.host_os === 'linux' && catalog.omarchy.detected) {
    return 'omarchy';
  }
  return catalog?.host_os ?? detectBrowserHostSurface();
}

export function resolveAppearance(
  theme: ThemePreference | undefined,
  palette: string | undefined,
  catalog: ThemeCatalogResponse | null,
): 'light' | 'dark' {
  if (theme === 'light' || theme === 'dark') {
    return theme;
  }
  if (palette === 'omarchy-live' && catalog?.omarchy.detected) {
    return catalog.omarchy.appearance === 'light' ? 'light' : 'dark';
  }
  return systemDarkPreference() ? 'dark' : 'light';
}

function findCustomPack(
  palette: string,
  catalog: ThemeCatalogResponse | null,
): CustomThemePack | null {
  if (!palette.startsWith('custom:') || !catalog) return null;
  const id = palette.slice('custom:'.length);
  return catalog.custom_themes.find(item => item.id === id) ?? null;
}

export function resolvePalette(
  palette: string | undefined,
  mode: ThemePreference,
  catalog: ThemeCatalogResponse | null,
): string {
  if (palette === 'omarchy-live') {
    const snapshot = catalog?.omarchy;
    return snapshot?.detected && (mode === 'auto' || mode === snapshot.appearance) ? palette : 'default';
  }
  return palette && findCustomPack(palette, catalog) ? palette : 'default';
}

function clearAppliedThemeVars(root: HTMLElement): void {
  const storage = root as unknown as Record<string, Set<string> | undefined>;
  const applied = storage[APPLIED_VAR_KEY];
  if (!applied) return;
  for (const prop of applied) {
    root.style.removeProperty(prop);
  }
  applied.clear();
}

function setThemeVar(root: HTMLElement, prop: string, rawValue: string | null | undefined): void {
  if (!rawValue || !isSafeCssValue(rawValue)) return;
  const storage = root as unknown as Record<string, Set<string> | undefined>;
  const applied = storage[APPLIED_VAR_KEY] ?? new Set<string>();
  storage[APPLIED_VAR_KEY] = applied;
  root.style.setProperty(prop, rawValue.trim());
  applied.add(prop);
}

export type TrayAppearance = Pick<TrayPrefs, 'theme' | 'theme_material' | 'theme_surface' | 'theme_palette'>;

export function applyDocumentThemeConfig(
  prefs: TrayAppearance | ThemePreference,
  catalog: ThemeCatalogResponse | null = null,
): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  const normalized: TrayAppearance =
    typeof prefs === 'string'
      ? {theme: prefs, theme_surface: 'auto', theme_palette: 'default'}
      : prefs;

  const palette = resolvePalette(normalized.theme_palette, normalized.theme, catalog);
  const surface = resolveSurface(normalized.theme_surface, catalog);
  const appearance = resolveAppearance(normalized.theme, palette, catalog);

  root.setAttribute('data-theme', appearance);
  root.setAttribute('data-surface', surface);
  root.setAttribute('data-material', surface === 'macos' ? (normalized.theme_material ?? 'glass') : 'matte');
  root.setAttribute('data-palette', palette);

  clearAppliedThemeVars(root);

  if (palette === 'omarchy-live' && catalog?.omarchy.detected) {
    const tokens = catalog.omarchy.tokens;
    for (const [key, cssVar] of Object.entries(TOKEN_CSS_VAR_MAP) as Array<[keyof ThemeModeTokens, string]>) {
      setThemeVar(root, cssVar, tokens[key]);
    }
    return;
  }

  const customPack = findCustomPack(palette, catalog);
  if (!customPack) return;

  setThemeVar(root, '--font-sans', customPack.font_sans);
  setThemeVar(root, '--font-mono', customPack.font_mono);
  const modeTokens = appearance === 'dark' ? customPack.dark : customPack.light;
  for (const [key, cssVar] of Object.entries(TOKEN_CSS_VAR_MAP) as Array<[keyof ThemeModeTokens, string]>) {
    setThemeVar(root, cssVar, modeTokens[key]);
  }
}
