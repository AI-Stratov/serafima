import {computed, h} from 'vue';

function attrs(el) {
  const out = {};
  if (el.className) out.class = el.className;
  if (el.tagName === 'A') Object.assign(out, {href: '#', title: el.title, 'data-url': el.dataset.url});
  if (el.tagName === 'OL' && el.start !== 1) out.start = el.start;
  return out;
}

function vnode(node) {
  if (node.nodeType === Node.TEXT_NODE) return node.textContent;
  return h(node.tagName.toLowerCase(), attrs(node), [...node.childNodes].map(vnode));
}

export default {
  name: 'Markdown',
  props: {text: String, caret: Boolean, render: Function},
  setup(props) {
    const nodes = computed(() => [...props.render(props.text).childNodes]);
    return () => {
      const list = nodes.value.map(vnode);
      if (!props.caret) return list;
      const caret = h('span', {class: 's-caret'});
      const last = nodes.value.at(-1);
      if (last?.tagName === 'P') list[list.length - 1] = h('p', [...last.childNodes].map(vnode).concat(caret));
      else list.push(caret);
      return list;
    };
  },
};
