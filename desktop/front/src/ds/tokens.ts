import source from './tokens.json';

const names = [
  ...source.color.tokens.map(token => token.name),
  ...source.shadow.tokens.map(token => token.name),
  ...source.spacing.tokens.map(token => token.name),
  ...source.radius.tokens.map(token => token.name),
  ...source.backdrop.tokens.map(token => token.name),
  ...source.size.tokens.map(token => token.name),
  ...Object.keys(source.type.families).map(name => `font-${name}`),
  ...source.type.groups.flatMap(group => group.styles.flatMap(style =>
    ['size', 'line-height', 'weight'].map(part => `type-${style.name}-${part}`))),
];

export const designTokens: Readonly<Record<string, string>> = Object.freeze(
  Object.fromEntries(names.map(name => [name, `var(--${name})`])),
);
