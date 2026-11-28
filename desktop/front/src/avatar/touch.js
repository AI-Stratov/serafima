const STROKE_SWING = 24;
const STROKE_TURNS = 4;
const STROKE_MS = 2000;
const PET_EVERY_MS = 4000;
const DOUBLE_MS = 300;
const DRAG_PX = 4;


export function createStroke(pet) {
  let last = null;
  let from = null;
  let dir = 0;
  let turns = [];
  let pettedAt = -Infinity;
  return {
    move(x, at) {
      if (last === null) {
        last = from = x;
        return;
      }
      const now = Math.sign(x - last);
      if (!now) return;
      if (now !== dir) {
        if (dir && Math.abs(last - from) >= STROKE_SWING) turns = [...turns.filter(t => at - t < STROKE_MS), at];
        dir = now;
        from = last;
      }
      last = x;
      if (turns.length < STROKE_TURNS || at - pettedAt < PET_EVERY_MS) return;
      pettedAt = at;
      turns = [];
      pet();
    },
    off() {
      last = from = null;
      dir = 0;
      turns = [];
    },
  };
}

export function createPointer({open, touch, drag}) {
  const stroke = createStroke(() => touch('pet'));
  let press = null;
  let clickTimer = null;
  return {
    down(e) {
      if (e.button === 0) press = {x: e.screenX, y: e.screenY, braid: !!e.target.closest?.('.braid')};
    },
    hover(e) {
      if (!e.buttons) stroke.move(e.screenX, e.timeStamp);
    },
    leave: stroke.off,
    move(e) {
      if (press && Math.hypot(e.screenX - press.x, e.screenY - press.y) > DRAG_PX) {
        press = null;
        drag();
      }
    },
    up() {
      if (!press) return;
      const braid = press.braid;
      press = null;
      if (clickTimer) {
        clearTimeout(clickTimer);
        clickTimer = null;
        touch(braid ? 'braid' : 'poke');
        return;
      }
      open();
      clickTimer = setTimeout(() => { clickTimer = null; }, DOUBLE_MS);
    },
    stop() {
      clearTimeout(clickTimer);
    },
  };
}
