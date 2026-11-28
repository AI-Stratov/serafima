function connectServer(onEvent, onDown, onSetup) {
  const tauri = window.__TAURI__;
  const here = {target: tauri.webviewWindow.getCurrentWebviewWindow().label};
  let seen = 0;
  let ready = false;
  const early = [];
  const safely = ev => {
    try {
      onEvent(ev);
    } catch (e) {
      console.error(e);
    }
  };
  const take = ({seq, ev}) => {
    if (seq <= seen) return;
    seen = seq;
    safely(ev);
  };
  Promise.all([
    tauri.event.listen('server', e => (ready ? take(e.payload) : early.push(e.payload)), here),
    tauri.event.listen('down', e => onDown(e.payload), here),
    ...(onSetup ? [tauri.event.listen('setup', e => onSetup(e.payload), here)] : []),
  ]).then(() => tauri.core.invoke('attach')).then(snap => {
    seen = snap.seq;
    snap.events.forEach(safely);
    if (snap.down) onDown(snap.down);
    if (snap.setup && onSetup) onSetup(true);
    ready = true;
    early.forEach(take);
  });
  return msg => tauri.core.invoke('send', {msg}).catch(() => false);
}
