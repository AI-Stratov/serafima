import {expect, test} from 'vitest';
import {render} from 'vitest-browser-vue';
import {defineComponent, h, ref} from 'vue';
import Button from '../../front/src/shell/design/Button.vue';
import Field from '../../front/src/shell/design/Field.vue';
import Status from '../../front/src/shell/design/Status.vue';
import MenuItem from '../../front/src/shell/design/MenuItem.vue';

test('public button forwards activate', async () => {
  const clicks: number[] = [];
  const page = await render(defineComponent({
    setup() {
      return () => h(Button, {primary: true, onActivate: () => clicks.push(1)}, {default: () => 'Отправить'});
    },
  }));
  await page.getByRole('button', {name: 'Отправить'}).click();
  await expect.poll(async () => clicks.length).toBe(1);
});

test('public field binds a value model', async () => {
  const page = await render(defineComponent({
    setup() {
      const value = ref('нижний');
      return () => h(Field, {modelValue: value.value, 'onUpdate:modelValue': (next: unknown) => { value.value = next as string; }});
    },
  }));
  const input = page.getByRole('textbox');
  await expect.element(input).toBeInTheDocument();
  await input.fill('верхний');
});

test('public status renders notice with bad state', async () => {
  const page = await render(defineComponent({
    setup() {
      return () => h(Status, {bad: true}, {default: () => 'Ошибка сети'});
    },
  }));
  await expect.element(page.getByRole('alert')).toBeInTheDocument();
});

test('public menu item owns popup state and emits the item index', async () => {
  const picked: number[] = [];
  const page = await render(defineComponent({
    setup() {
      return () => h(MenuItem, {items: [{text: 'Первый'}, {text: 'Второй', tick: true}], onItem: (index: number) => picked.push(index)}, {default: () => 'Меню'});
    },
  }));
  await page.getByRole('button', {name: 'Меню'}).click();
  await page.getByRole('menuitem').filter({hasText: 'Второй'}).click();
  await expect.poll(async () => picked.length).toBe(1);
  expect(picked[0]).toBe(1);
  await expect.poll(async () => page.getByRole('menuitem').length).toBe(0);
});
