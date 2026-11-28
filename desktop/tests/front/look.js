export async function ready() {
  document.body.getBoundingClientRect();
  await Promise.all(['400', '600'].map(w => document.fonts.load(`${w} 13px Commissioner`, 'Жж Aa')));
  await document.fonts.ready;
  if (!document.fonts.check('13px Commissioner', 'Жж Aa')) throw new Error('Commissioner не загрузился, проверка шла бы на запасном шрифте');
}

const folded = el => {
  const d = el.closest('details:not([open])');
  return !!d && !d.querySelector(':scope > summary').contains(el);
};

const clip = (r, el) => {
  let {left, right, top, bottom} = r;
  for (let box = el.parentElement; box; box = box.parentElement) {
    if (box.tagName !== 'MAIN' && !['auto', 'scroll'].includes(getComputedStyle(box).overflowY)) continue;
    const m = box.getBoundingClientRect();
    left = Math.max(left, m.left);
    right = Math.min(right, m.right);
    top = Math.max(top, m.top);
    bottom = Math.min(bottom, m.bottom);
  }
  return {left, right, top, bottom, width: Math.max(0, right - left), height: Math.max(0, bottom - top)};
};
const shown = el => clip(el.getBoundingClientRect(), el);

const pieces = el => [...el.getClientRects()].map(r => clip(r, el)).filter(r => r.width > 0 && r.height > 0);
const visible = el => {
  const r = shown(el);
  return r.width > 0 && r.height > 0 && !folded(el);
};

const covered = root => {
  const pops = [...root.querySelectorAll('.s-pop')].filter(visible).map(p => p.getBoundingClientRect());
  return el => !el.closest('.s-pop') && pops.some(p => meet(p, el.getBoundingClientRect()));
};
const meet = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
const name = el => `${el.tagName.toLowerCase()}.${[...el.classList].join('.')} «${el.textContent.trim().slice(0, 40)}»`;
const LEAVES = 'button, input, select, textarea, time, span, b, small, strong, h2, .s-group-title, .done-when, .s-hint, .why, li, th, td, .value, .s-empty';

export function problems(root) {
  const found = [];
  const main = root.querySelector('main');
  const box = main.getBoundingClientRect();
  if (main.scrollWidth > main.clientWidth) found.push('содержимое шире окна');
  const outer = root.getBoundingClientRect();
  for (const el of root.querySelectorAll('*')) {
    if (!visible(el) || el.closest('pre, .s-numbers, .s-sr')) continue;
    const r = el.getBoundingClientRect();
    const edge = main.contains(el) ? box : outer;
    if (r.left < edge.left - 0.5 || r.right > edge.right + 0.5) found.push(`за краем: ${name(el)}`);
    const style = getComputedStyle(el);
    if (el.scrollWidth > el.clientWidth + 1 && style.overflowX !== 'visible' && style.textOverflow !== 'ellipsis') found.push(`обрезано: ${name(el)}`);
  }
  for (const el of root.querySelectorAll(LEAVES)) {
    const r = el.getBoundingClientRect();
    if (r.width < 1 && r.height > 0 && el.textContent.trim() && !el.closest('.s-sr') && !folded(el)) found.push(`сжато в ноль: ${name(el)}`);
  }
  const under = covered(root);
  const leaves = [...root.querySelectorAll(LEAVES)].filter(el => visible(el) && !under(el));
  const parts = leaves.map(pieces);
  for (let i = 0; i < leaves.length; i++) {
    for (let j = i + 1; j < leaves.length; j++) {
      if (leaves[i].contains(leaves[j]) || leaves[j].contains(leaves[i])) continue;
      if (parts[i].some(a => parts[j].some(b => meet(a, b)))) found.push(`наложились: ${name(leaves[i])} и ${name(leaves[j])}`);
    }
  }
  for (const el of root.querySelectorAll('.s-btn, .s-nav button')) {
    const h = el.getBoundingClientRect().height;
    if (visible(el) && h !== 28 && h !== 32) found.push(`кнопка высотой ${h}: ${name(el)}`);
  }
  const rows = new Map();
  for (const el of [...root.querySelectorAll('.s-btn')].filter(visible)) rows.set(el.parentElement, [...rows.get(el.parentElement) || [], el]);
  for (const buttons of rows.values()) {
    for (let i = 0; i < buttons.length; i++) {
      const a = buttons[i].getBoundingClientRect();
      for (const other of buttons.slice(i + 1)) {
        const b = other.getBoundingClientRect();
        if (Math.min(a.bottom, b.bottom) > Math.max(a.top, b.top) && a.height !== b.height) found.push(`в одном ряду разной высоты: ${name(buttons[i])} и ${name(other)}`);
      }
    }
  }
  for (const el of [...root.querySelectorAll('button, input, select, textarea, summary')].filter(el => visible(el) && !under(el))) {
    const r = el.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    const seen = shown(el);
    if (y < seen.top || y > seen.bottom) continue;
    const clip = el.closest('main') ? box : {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
    if (x < clip.left || x > clip.right || y < clip.top || y > Math.min(clip.bottom, innerHeight)) continue;
    const hit = document.elementFromPoint(x, y);
    if (!hit || !(hit === el || el.contains(hit))) found.push(`не нажать, сверху ${hit ? name(hit) : 'пусто'}: ${name(el)}`);
  }
  for (const el of root.querySelectorAll('.s-field')) {
    const h = el.getBoundingClientRect().height;
    if (visible(el) && h !== 32) found.push(`поле высотой ${h}: ${name(el)}`);
  }
  return found;
}


const TAIL = 10;


export function avatarProblems(root) {
  const found = [];
  const win = {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
  const out = (r, what) => {
    if (r.left < win.left - 0.5 || r.top < win.top - 0.5 || r.right > win.right + 0.5 || r.bottom > win.bottom + 0.5) found.push(`за окном: ${what}`);
  };
  const [say, badge, fig] = ['.s-say', '.s-badge', '.fig'].map(s => root.querySelector(s));
  const tail = say && (r => ({left: r.left, right: r.right, top: r.top, bottom: r.bottom + TAIL}))(say.getBoundingClientRect());
  if (fig) out(fig.getBoundingClientRect(), 'Сима');
  if (say) {
    out(tail, 'реплика');
    const text = say.firstElementChild;
    if (text.scrollWidth > text.clientWidth + 1) found.push('реплика обрезана по ширине');
    if (fig && meet(tail, fig.getBoundingClientRect())) found.push('реплика налезла на Симу');
  }
  if (badge) {
    out(badge.getBoundingClientRect(), 'бейдж');
    if (say && meet(tail, badge.getBoundingClientRect())) found.push('бейдж налез на реплику');
  }
  return found;
}
