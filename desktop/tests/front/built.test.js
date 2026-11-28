import {expect, test} from 'vitest';
import {commands} from 'vitest/browser';

test('аватар: окно прозрачное, позы и связь подключены, поза нарисована', async () => {
  const shown = await commands.openBuilt('avatar.html', [{type: 'face', pose: 'working'}], '.pose svg');
  expect(shown).toEqual({
    background: ['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)'],
    globals: {simaSvg: 'function', connectServer: 'function'},
    pose: 'p-cooking',
    errors: [],
  });
});
