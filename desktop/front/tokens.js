import {readFileSync, writeFileSync} from 'node:fs';

const block = (selector, vars) => `${selector}{${vars.map(([k, v]) => `--${k}:${v};`).join('')}}`;

export function tokensCss(json) {
  const t = JSON.parse(json);
  const [light, dark] = t.color.themes.map(th => th.id);
  const themed = th => ['color', 'shadow'].flatMap(f => t[f].tokens.map(c => [c.name, typeof c.value === 'string' ? c.value : c.value[th] ?? c.value[light]]));
  const fixed = [
    ...['spacing', 'radius', 'backdrop', 'size'].flatMap(f => t[f].tokens.map(c => [c.name, c.value])),
    ...Object.entries(t.type.families).map(([k, v]) => [`font-${k}`, v]),
    ...t.type.groups.flatMap(group => group.styles.flatMap(style => [
      [`type-${style.name}-size`, style.fontSize],
      [`type-${style.name}-line-height`, String(style.lineHeight)],
      [`type-${style.name}-weight`, String(style.fontWeight)],
    ])),
  ];
  return [
    '/* Собран из front/src/ds/tokens.json при сборке, руками не править. */',
    block(`:root,[data-theme="${light}"]`, themed(light)),
    `@media (prefers-color-scheme:dark){${block(`:root:not([data-theme="${light}"])`, themed(dark))}}`,
    block(`[data-theme="${dark}"]`, themed(dark)),
    block(':root', fixed),
    '',
  ].join('\n');
}

const moduleId = 'virtual:serafima-tokens.css';
const resolvedId = `\0${moduleId}`;

export const tokens = (from, to) => ({
  name: 'tokens',
  resolveId(id) {
    if (id === moduleId) return resolvedId;
  },
  load(id) {
    if (id !== resolvedId) return;
    this.addWatchFile(from);
    return tokensCss(readFileSync(from, 'utf8'));
  },
  buildStart() {
    this.addWatchFile(from);
    if (to) writeFileSync(to, tokensCss(readFileSync(from, 'utf8')));
  },
});
