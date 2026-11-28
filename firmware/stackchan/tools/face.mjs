// Кадры лица для экрана робота: позы и анимации аватара из клиента на маке, снятые Chrome без окна.
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import vm from 'node:vm';

import {crop, decode, encode} from './png.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const UI = resolve(process.env.SIMA_UI ?? join(here, '../../desktop/ui'));
const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const OUT = resolve(here, '../face');
const SCREEN_W = 320, SCREEN_H = 240;
const VIEW = [0, 10, 200, 150];
const BACKGROUND = '#E8F1FA';

/** Кадр шире экрана на столько точек с каждой стороны: фигура покачивается целиком, и под ней не должно открываться пустое. */
const PAD = 12;
const SCALE = SCREEN_W / VIEW[2];
const W = SCREEN_W + 2 * PAD, H = SCREEN_H + 2 * PAD;
const FRAME_VIEW = [VIEW[0] - PAD / SCALE, VIEW[1] - PAD / SCALE, VIEW[2] + 2 * PAD / SCALE, VIEW[3] + 2 * PAD / SCALE].join(' ');
const MOTION_STEP_MS = 80;
const LOOP_STEP_MS = 100;
const COLS = 8;

/** Точка в центре лица: её сдвиг при покачивании фигуры и головы становится сдвигом всего кадра на экране робота. */
const PROBE = '<circle class="probe" cx="100" cy="98" r="1" fill="none"/>';
const FACE = '<ellipse cx="100" cy="98" rx="47" ry="45"';

function avatar() {
  const ctx = vm.createContext({});
  vm.runInContext(readFileSync(join(UI, 'sima.js'), 'utf8'), ctx);
  vm.runInContext(`const eyeOwn = eyeLook;
    var gaze = null;
    eyeLook = (x, y, dx = 0, dy = 0, star = false) => gaze ? eyeOwn(x, y, gaze[0], gaze[1], star) : eyeOwn(x, y, dx, dy, star);`, ctx);
  return {
    svg(pose, look = null) {
      ctx.look = look;
      const svg = vm.runInContext(`gaze = look; sima(${JSON.stringify(pose)})`, ctx);
      if (!svg.includes(FACE)) throw new Error('в sima.js не нашлось овала лица - сдвиг фигуры не измерить');
      return svg.replace(FACE, PROBE + FACE);
    },
  };
}

/** Имена совпадают с `sima::Face` с точностью до заглавной буквы: прошивка без кадров позы не соберётся. */
const POSES = ['hunger1', 'hunger2', 'hunger3', 'think', 'cooking', 'talk', 'served', 'frown', 'tired', 'sleep', 'listen', 'poke', 'reach', 'ask', 'pleased', 'huff',
  'dizzy', 'upturned', 'fellforward', 'fellback', 'fellleft', 'fellright', 'calm', 'dream', 'note'];

/** Кадры без анимации, как у клиента при prefers-reduced-motion, только рот в основе закрыт: открытый - вставка. */
const STILL = `.cell:not(.live) *{animation:none!important}.cell:not(.live) .zz{opacity:1}.talkA{opacity:0}.talkB{opacity:1}
.live .blink,.live .talkA,.live .talkB,.live .still{animation:none!important}.live .still.zz{opacity:1}`;

/** Вставки поверх основы: что меняется и где это искать на странице. `gaze` - сдвиг зрачков, `css` - правило вместо анимации клиента. */
const LAYERS = {
  blink: {css: '.blink{transform:scaleY(.12)}', parts: '.blink'},
  mouth: {css: '.talkA{opacity:1}.talkB{opacity:0}', parts: '.talkA,.talkB'},
  front: {gaze: [0, 0], parts: '.blink'},
};

/** Обводка не входит в рамку элемента, а сглаживание случайно расходится на краях между снимками: вставка берётся с запасом. */
const MARGIN = 5;

/** Общее для всех запусков Chrome: какие части анимированы и как поставить анимацию на нужное мгновение. Покачивание фигуры и головы идёт сдвигом кадра, моргание и рот - своими вставками. */
const RUNTIME = `
const SKIP = ['fig', 'nod', 'ponder', 'blink', 'talkA', 'talkB', 'probe'];
const MOTION = ['fig', 'nod', 'ponder'];
const has = (el, list) => list.some(c => el.classList.contains(c));
const period = a => { const t = a.effect.getComputedTiming(); return t.duration * (String(t.direction).includes('alternate') ? 2 : 1); };
const at = (a, t) => { a.pause(); a.currentTime = 10 * period(a) + t; };
const box = (el, cell) => { const c = cell.getBoundingClientRect(), b = el.getBoundingClientRect(); return [b.left - c.left, b.top - c.top, b.right - c.left, b.bottom - c.top]; };
const union = (a, b) => a ? [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])] : b;
const centre = (el, cell) => { const b = box(el, cell); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; };
const parts = cell => [...cell.querySelectorAll('svg *')];
for (const cell of document.querySelectorAll('.cell.live:not(.probe-cell)')) {
  const all = parts(cell), run = (cell.dataset.run || '').split(',').filter(Boolean).map(Number), t = Number(cell.dataset.t || 0);
  for (const el of all) {
    if (has(el, MOTION)) el.getAnimations().forEach(a => a.cancel());
    else if (!has(el, SKIP) && el.getAnimations().length) {
      if (run.includes(all.indexOf(el))) el.getAnimations().forEach(a => at(a, t));
      else el.classList.add('still');
    }
  }
}`;

const DISCOVER = `
const report = [...document.querySelectorAll('.cell.probe-cell')].map(cell => {
  const all = parts(cell), probe = cell.querySelector('.probe');
  const moving = all.filter(el => has(el, MOTION)).flatMap(el => el.getAnimations());
  let motion = null;
  if (moving.length) {
    const p = Math.max(...moving.map(period)), n = Math.min(40, Math.max(4, Math.round(p / ${MOTION_STEP_MS})));
    const points = [];
    for (let k = 0; k < n; k++) {
      moving.forEach(a => { a.pause(); a.currentTime = 10 * p + k * p / n; });
      points.push(centre(probe, cell));
    }
    moving.forEach(a => a.cancel());
    const rest = centre(probe, cell);
    motion = {period: Math.round(p), steps: points.map(([x, y]) => [Math.round(x - rest[0]), Math.round(y - rest[1])])};
  }
  const loops = [];
  for (const el of all) {
    if (has(el, SKIP)) continue;
    const anims = el.getAnimations();
    if (!anims.length) continue;
    const p = Math.max(...anims.map(period)), n = Math.min(16, Math.max(4, Math.round(p / ${LOOP_STEP_MS})));
    let b = null;
    for (let k = 0; k < n; k++) {
      anims.forEach(a => at(a, k * p / n));
      b = union(b, box(el, cell));
    }
    anims.forEach(a => a.cancel());
    loops.push({id: all.indexOf(el), period: Math.round(p), n, box: union(b, box(el, cell))});
  }
  return {motion, loops};
});
document.getElementById('report').textContent = JSON.stringify(report);`;

const MEASURE = `
const layers = ${JSON.stringify(Object.fromEntries(Object.entries(LAYERS).map(([k, l]) => [k, l.parts])))};
const boxes = [...document.querySelectorAll('.cell')].map(cell => {
  const out = {};
  for (const [layer, sel] of Object.entries(layers)) {
    const r = [...cell.querySelectorAll(sel)].map(p => box(p, cell));
    if (r.length) out[layer] = r.reduce(union, null);
  }
  return out;
});
document.getElementById('report').textContent = JSON.stringify(boxes);`;

function page(cells, script) {
  const css = readFileSync(join(UI, 'sima.css'), 'utf8');
  const layerCss = Object.entries(LAYERS).filter(([, l]) => l.css).map(([k, l]) => l.css.replace(/(^|\})\s*\./g, `$1.v-${k} .`)).join('\n');
  const cell = (c, i) => {
    const data = c.run ? ` data-run="${c.run.join(',')}" data-t="${c.t}"` : '';
    return `<div class="cell v-${c.layer ?? 'base'}${c.live ? ' live' : ''}${c.probe ? ' probe-cell' : ''}"${data} style="left:${(i % COLS) * W}px;top:${Math.floor(i / COLS) * H}px"><svg class="p-${c.pose}" viewBox="${FRAME_VIEW}">${c.svg}</svg></div>`;
  };
  return `<!doctype html><meta charset="utf-8"><style>${css}
html,body{margin:0;padding:0;background:${BACKGROUND};display:block;height:auto;overflow:hidden}
.cell{position:absolute;width:${W}px;height:${H}px;overflow:hidden;background:${BACKGROUND}}
.cell svg{display:block;width:${W}px;height:${H}px;overflow:hidden}
#report{display:none}
${STILL}
${layerCss}
</style>${cells.map(cell).join('')}
<div id="report"></div><script>${RUNTIME}${script}</script>`;
}

function chrome(dir, html, args) {
  writeFileSync(join(dir, 'page.html'), html);
  return execFileSync(CHROME, ['--headless', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
    '--force-color-profile=srgb', `--user-data-dir=${join(dir, 'profile')}`, ...args, `file://${join(dir, 'page.html')}`],
  {stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 256 << 20}).toString();
}

function report(dom) {
  return JSON.parse(dom.match(/<div id="report">([^<]*)<\/div>/)[1]);
}

function overlaps(a, b) {
  return a[0] - MARGIN < b[2] + MARGIN && b[0] - MARGIN < a[2] + MARGIN && a[1] - MARGIN < b[3] + MARGIN && b[1] - MARGIN < a[3] + MARGIN;
}

/** Части с одним периодом, что задевают друг друга, идут одной вставкой: иначе одна затирала бы другую. */
function group(loops) {
  const groups = loops.map(l => ({ids: [l.id], period: l.period, n: l.n, box: l.box}));
  for (let merged = true; merged;) {
    merged = false;
    for (let i = 0; i < groups.length && !merged; i++) {
      for (let j = i + 1; j < groups.length && !merged; j++) {
        const a = groups[i], b = groups[j];
        if (a.period !== b.period || !overlaps(a.box, b.box)) continue;
        a.ids.push(...b.ids);
        a.box = [Math.min(a.box[0], b.box[0]), Math.min(a.box[1], b.box[1]), Math.max(a.box[2], b.box[2]), Math.max(a.box[3], b.box[3])];
        groups.splice(j, 1);
        merged = true;
      }
    }
  }
  return groups;
}

function region(...boxes) {
  const [left, top, right, bottom] = boxes.reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])]);
  const x = Math.max(0, Math.floor(left) - MARGIN), y = Math.max(0, Math.floor(top) - MARGIN);
  return {x, y, w: Math.min(W, Math.ceil(right) + MARGIN) - x, h: Math.min(H, Math.ceil(bottom) + MARGIN) - y};
}

/** Три запуска Chrome: что движется, рамки вставок, снимок всех кадров сеткой. */
function main() {
  const sima = avatar();
  const dir = mkdtempSync(join(tmpdir(), 'sima-face-'));
  try {
    const probes = POSES.map(pose => ({pose, svg: sima.svg(pose), live: true, probe: true}));
    const found = report(chrome(dir, page(probes, DISCOVER), ['--dump-dom', `--window-size=${W},${H}`]));
    const cells = [];
    const plan = {};
    POSES.forEach((pose, i) => {
      const base = sima.svg(pose);
      const motion = found[i].motion;
      if (motion && motion.steps.some(([x, y]) => Math.abs(x) > PAD || Math.abs(y) > PAD)) {
        console.warn(`${pose}: фигура уходит дальше ${PAD} точек, сдвиг урезан`);
        motion.steps = motion.steps.map(s => s.map(v => Math.max(-PAD, Math.min(PAD, v))));
      }
      plan[pose] = {motion, loops: group(found[i].loops)};
      cells.push({pose, svg: base});
      for (const [layer, l] of Object.entries(LAYERS)) {
        const svg = l.gaze ? sima.svg(pose, l.gaze) : base;
        if (l.gaze && svg === base) continue;
        cells.push({pose, layer, svg});
      }
      plan[pose].loops.forEach((g, k) => {
        for (let f = 0; f < g.n; f++) cells.push({pose, loop: k, frame: f, svg: base, live: true, run: g.ids, t: Math.round(f * g.period / g.n)});
      });
    });
    const html = page(cells, MEASURE);
    const boxes = report(chrome(dir, html, ['--dump-dom', `--window-size=${W},${H}`]));
    chrome(dir, html, [`--window-size=${COLS * W},${Math.ceil(cells.length / COLS) * H}`, `--screenshot=${join(dir, 'page.png')}`]);
    const sheet = decode(readFileSync(join(dir, 'page.png')));
    const shot = i => crop(sheet, (i % COLS) * W, Math.floor(i / COLS) * H, W, H);

    mkdirSync(OUT, {recursive: true});
    for (const f of readdirSync(OUT)) if (f.endsWith('.png')) rmSync(join(OUT, f));
    const manifest = {background: BACKGROUND, width: W, height: H, pad: PAD, poses: {}};
    let total = 0, files = 0;
    const save = (name, img) => {
      const png = encode(img);
      writeFileSync(join(OUT, name), png);
      total += png.length;
      files += 1;
      return name;
    };
    let baseBoxes = null;
    cells.forEach((c, i) => {
      const entry = manifest.poses[c.pose] ??= {};
      if (c.loop !== undefined) {
        const g = plan[c.pose].loops[c.loop];
        const r = region(g.box);
        entry.loops ??= [];
        const loop = entry.loops[c.loop] ??= {x: r.x, y: r.y, period: g.period, frames: []};
        loop.frames.push(save(`${c.pose}-loop${c.loop}-${c.frame}.png`, crop(shot(i), r.x, r.y, r.w, r.h)));
        return;
      }
      if (!c.layer) {
        entry.base = save(`${c.pose}.png`, shot(i));
        if (plan[c.pose].motion) entry.motion = plan[c.pose].motion;
        baseBoxes = boxes[i];
        return;
      }
      if (!boxes[i][c.layer]) return;
      const r = region(baseBoxes[c.layer], boxes[i][c.layer]);
      entry[c.layer] = {file: save(`${c.pose}-${c.layer}.png`, crop(shot(i), r.x, r.y, r.w, r.h)), x: r.x, y: r.y};
    });
    writeFileSync(join(OUT, 'frames.json'), JSON.stringify(manifest, null, 2) + '\n');
    console.log(`кадры лица: ${POSES.length} поз, ${files} файлов, ${Math.round(total / 1024)} КБ PNG в ${OUT}`);
  } finally {
    rmSync(dir, {recursive: true, force: true});
  }
}

main();
