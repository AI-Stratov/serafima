const el = tag => document.createElement(tag);

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[([^\]\n]{1,200})\]\((https?:\/\/[^\s)]{1,2000})\))|(https?:\/\/[^\s<>()«»"']+[^\s<>().,;:!?«»"'])/g;
const BLOCK_START = /^(```|\s*\||\s*[-*] |\s*\d+[.)] |#{1,6} )/;

function link(label, url) {
  const a = el('a');
  a.textContent = label;
  a.href = '#';
  a.title = url;
  a.dataset.url = url;
  return a;
}

function inline(text, parent) {
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    if (m[1]) {
      const code = el('code');
      code.textContent = m[1].slice(1, -1);
      parent.appendChild(code);
    } else if (m[2]) {
      const b = el('strong');
      inline(m[2].slice(2, -2), b);
      parent.appendChild(b);
    } else if (m[3]) {
      parent.appendChild(link(m[4], m[5]));
    } else {
      parent.appendChild(link(m[6], m[6]));
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}

function table(rows) {
  const cells = row => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
  const t = el('table');
  rows.filter(r => !/^\s*\|?\s*:?-{3,}/.test(r)).forEach((row, i) => {
    const tr = el('tr');
    for (const c of cells(row)) {
      const td = el(i === 0 ? 'th' : 'td');
      inline(c, td);
      tr.appendChild(td);
    }
    t.appendChild(tr);
  });
  const wrap = el('div');
  wrap.className = 'table';
  wrap.appendChild(t);
  return wrap;
}


const indent = line => line.match(/^\s*/)[0].replace(/\t/g, '    ').length;


function renderMarkdown(text) {
  const out = document.createDocumentFragment();
  const lines = text.replace(/\r/g, '').split('\n');
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith('```')) {
      const buf = [];
      for (i++; i < lines.length && !lines[i].startsWith('```'); i++) buf.push(lines[i]);
      i++;
      const pre = el('pre');
      pre.textContent = buf.join('\n');
      out.appendChild(pre);
    } else if (/^\s*\|/.test(line)) {
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
      out.appendChild(table(rows));
    } else if (/^\s*([-*]|\d+[.)]) /.test(line)) {
      const base = indent(line);
      const ordered = /^\s*\d/.test(line);
      const marker = ordered ? /^\s*\d+[.)] / : /^\s*[-*] /;
      const list = el(ordered ? 'ol' : 'ul');
      if (ordered) list.start = parseInt(line.trim(), 10);
      let li = null;
      do {
        const current = lines[i];
        const deeper = indent(current) > base + 1;
        if (!deeper && marker.test(current)) {
          li = el('li');
          inline(current.replace(marker, ''), li);
          list.appendChild(li);
        } else if (li && deeper && current.trim()) {
          const nested = current.trim().match(/^([-*]|(\d+)[.)]) (.*)$/);
          if (nested) {
            const kind = nested[2] ? 'OL' : 'UL';
            let sub = li.lastElementChild;
            if (!sub || sub.tagName !== kind) {
              sub = li.appendChild(el(kind.toLowerCase()));
              if (nested[2]) sub.start = parseInt(nested[2], 10);
            }
            const inner = el('li');
            inline(nested[3], inner);
            sub.appendChild(inner);
          } else {
            li.appendChild(el('br'));
            inline(current.trim(), li);
          }
        } else {
          break;
        }
        i++;
      } while (i < lines.length);
      out.appendChild(list);
    } else if (/^#{1,6} /.test(line)) {
      const p = el('p');
      const b = el('strong');
      inline(line.replace(/^#+ /, ''), b);
      p.appendChild(b);
      out.appendChild(p);
      i++;
    } else if (!line.trim()) {
      i++;
    } else {
      const p = el('p');
      let first = true;
      while (i < lines.length && lines[i].trim() && !BLOCK_START.test(lines[i])) {
        if (!first) p.appendChild(el('br'));
        inline(lines[i++], p);
        first = false;
      }
      out.appendChild(p);
    }
  }
  return out;
}
