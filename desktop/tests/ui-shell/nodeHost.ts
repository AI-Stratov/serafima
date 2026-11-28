import {createRenderer, nextTick} from 'vue';

export class NodeDocument extends EventTarget {visibilityState = 'visible'; activeElement: NodeElement | null = null;}
export class NodeElement extends EventTarget {
  readonly props: Record<string, unknown> = {};
  readonly children: NodeElement[] = [];
  readonly handlers = new Map<string, EventListener>();
  parent: NodeElement | null = null;
  text = ''; value = ''; disabled = false; checked = false; composing = false;
  scrollHeight = 0; scrollTop = 0; clientHeight = 0;
  readonly tagName: string;
  type: string;
  constructor(readonly tag: string, readonly document: NodeDocument) {super(); this.tagName = tag.toUpperCase(); this.type = tag === 'textarea' ? 'textarea' : 'text';}
  get parentNode(): NodeElement | null {return this.parent;}
  getRootNode(): NodeDocument {return this.document;}
  focus(): void {this.document.activeElement = this;}
  override dispatchEvent(event: Event): boolean {const accepted = super.dispatchEvent(event); if (event.bubbles && !event.cancelBubble) this.parent?.dispatchEvent(event); return accepted;}
}

export function nodeRenderer(document: NodeDocument) {
  return createRenderer<NodeElement, NodeElement>({
    insert: (node, parent, anchor = null) => {if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1); node.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1; if (index < 0) parent.children.push(node); else parent.children.splice(index, 0, node);},
    remove: node => {if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1); node.parent = null;},
    createElement: tag => new NodeElement(tag, document),
    createText: value => {const node = new NodeElement('#text', document); node.text = value; return node;},
    createComment: value => {const node = new NodeElement('#comment', document); node.text = value; return node;},
    setText: (node, value) => {node.text = value;},
    setElementText: (node, value) => {for (const child of node.children) child.parent = null; node.children.splice(0); node.text = value;},
    parentNode: node => node.parent,
    nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
    setScopeId: (node, id) => {node.props[id] = '';},
    insertStaticContent: (content, parent, anchor) => {const node = new NodeElement('#static', document); node.text = content.replace(/<[^>]*>/g, ''); node.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1; if (index < 0) parent.children.push(node); else parent.children.splice(index, 0, node); return [node, node];},
    patchProp(node, key, previous, value) {
      node.props[key] = value;
      if (key === 'value') {node.value = value == null ? '' : String(value); (node as unknown as {_value: unknown})._value = value;}
      if (key === 'disabled') node.disabled = value === '' || value === true;
      if (key === 'checked') node.checked = Boolean(value);
      if (key === 'type') node.type = String(value);
      if (key.startsWith('on') && !key.startsWith('onUpdate:')) {
        const old = node.handlers.get(key); if (old) node.removeEventListener(key.slice(2).toLowerCase(), old);
        if (value) {const listener: EventListener = event => {for (const handler of Array.isArray(value) ? value : [value]) handler(event);}; node.handlers.set(key, listener); node.addEventListener(key.slice(2).toLowerCase(), listener);}
      }
    },
  });
}
export function nodes(node: NodeElement, predicate: (node: NodeElement) => boolean): NodeElement[] {return [...(predicate(node) ? [node] : []), ...node.children.flatMap(child => nodes(child, predicate))];}
export function testId(root: NodeElement, id: string): NodeElement {const value = nodes(root, node => node.props['data-testid'] === id)[0]; if (!value) throw new Error(`Missing ${id}`); return value;}
export async function settle(): Promise<void> {for (let index = 0; index < 50; index += 1) {await Promise.resolve(); await nextTick();}}
