import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const isElement = n => n.tagName !== '#text';

class Node {
  constructor(tag) {
    this.tagName = tag;
    this.childNodes = [];
    this.dataset = {};
    this.attributes = {};
    this.className = '';
    this.parentNode = null;
  }
  adopt(nodes) {
    const flat = nodes.flatMap(n => (n.tagName === '#fragment' ? n.childNodes.splice(0) : [n]));
    for (const n of flat) {
      n.parentNode?.childNodes.splice(n.parentNode.childNodes.indexOf(n), 1);
      n.parentNode = this;
    }
    return flat;
  }
  appendChild(child) {
    this.childNodes.push(...this.adopt([child]));
    return child;
  }
  append(...nodes) {
    this.childNodes.push(...this.adopt(nodes));
  }
  replaceChildren(...nodes) {
    for (const n of this.childNodes) n.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
  }
  remove() {
    this.parentNode?.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1);
    this.parentNode = null;
  }

  getBoundingClientRect() {
    return this.rect ?? {top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0};
  }
  get children() {
    return this.childNodes.filter(isElement);
  }
  get lastElementChild() {
    return this.children.at(-1) ?? null;
  }

  querySelectorAll(selector) {
    const [, tag, key, value] = selector.match(/^(\w*)\[data-([\w-]+)(?:="([^"]*)")?\]$/);
    const prop = key.replace(/-(\w)/g, (_, c) => c.toUpperCase());
    return [...walk(this)].filter(n => isElement(n)
      && (!tag || n.tagName === tag.toUpperCase())
      && n.dataset[prop] !== undefined
      && (value === undefined || n.dataset[prop] === value));
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }
  get textContent() {
    return this.text ?? this.childNodes.map(n => n.textContent).join('');
  }
  set textContent(text) {
    this.replaceChildren();
    this.text = String(text);
  }
}


function element(tag) {
  return new Proxy(new Node(tag), {
    set(node, key, value) {
      if (key === 'innerHTML' || key === 'outerHTML' || String(key).startsWith('on')) node.attributes[key] = value;
      node[key] = value;
      return true;
    },
  });
}

function makeDocument() {
  const body = element('BODY');
  return {
    body,
    createElement: tag => element(tag.toUpperCase()),
    createTextNode: text => Object.assign(new Node('#text'), {text: String(text)}),
    createDocumentFragment: () => new Node('#fragment'),
    querySelectorAll: () => [],
    addEventListener() {},
    querySelectorAll: () => [],
  };
}


export function fakeTauri(label, answers = {}) {
  const listened = [];
  const sent = [];
  const called = [];
  const api = {
    webviewWindow: {getCurrentWebviewWindow: () => ({label})},
    event: {
      listen: (name, handler, options) => {
        listened.push({name, options, handler});
        return Promise.resolve(() => {});
      },
    },
    core: {
      invoke: (cmd, args) => {
        called.push(cmd);
        if (cmd === 'attach') return Promise.resolve({seq: 0, events: [], down: null, setup: false});
        if (cmd === 'send') sent.push(args.msg);
        if (cmd in answers) return answers[cmd](args);
        return Promise.resolve(true);
      },
    },
  };
  return {api, listened, sent, called};
}


export function load(files, globals = {}) {
  const document = makeDocument();
  const context = vm.createContext({
    document,
    CSS: {escape: s => s},
    ResizeObserver: class { observe() {} },
    TextEncoder,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    console,
    ...globals,
  });
  context.window = context;
  for (const file of [].concat(files)) {
    vm.runInContext(readFileSync(new URL(`../../ui/${file}`, import.meta.url), 'utf8'), context, {filename: file});
  }
  return context;
}

export function* walk(node) {
  for (const child of node.childNodes) {
    yield child;
    yield* walk(child);
  }
}
