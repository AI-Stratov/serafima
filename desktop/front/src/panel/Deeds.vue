<script setup>
import {computed, h, reactive, ref} from 'vue';

const props = defineProps({group: Object});
const open = ref(null);
const toggle = i => { open.value = open.value === i ? null : i; };
const unfolded = reactive(new Set());
const fold = at => (unfolded.has(at) ? unfolded.delete(at) : unfolded.add(at));


function Step({d, tag = 'span'}, {emit}) {
  const what = d.doing || d.what || d.key;
  return h(tag, {
    class: ['item', {change: d.ok && !d.read, fail: !d.ok, more: d.detail}],
    title: d.detail ? 'Подробнее' : undefined,
    onClick: () => d.detail && emit('more'),
  }, [what, d.outcome ? h('span', {class: 'outcome'}, ` - ${d.outcome}`) : null]);
}
Step.props = ['d', 'tag'];
Step.emits = ['more'];

const plural = (n, [one, few, many]) => (n % 100 >= 11 && n % 100 <= 14 ? many : [many, one, few, few, few, many, many, many, many, many][n % 10]);


const parts = computed(() => {
  const out = [];
  props.group.deeds.forEach((d, i) => {
    const last = out.at(-1);
    if (d.place && last?.place === d.place) last.items.push(i);
    else out.push({place: d.place, items: [i]});
  });
  return out.map(p => {
    if (p.items.length < 2) return {single: p.items[0]};
    const deeds = p.items.map(i => props.group.deeds[i]);
    const n = deeds.length;
    const said = deeds.every(d => d.read) ? `посмотрела ${n} ${plural(n, ['место', 'места', 'мест'])}` : `${n} ${plural(n, ['шаг', 'шага', 'шагов'])}`;
    return {at: p.items[0], items: p.items, failed: p.items.filter(i => !props.group.deeds[i].ok), said: `${said} ${p.place}`};
  });
});
</script>

<template>
  <div class="s-deeds">
    <span class="head">{{ group.head }}</span> <span class="items">
      <template v-for="(part, k) in parts" :key="k">
        <span v-if="k" class="sep"> · </span>
        <template v-if="part.items">
          <button type="button" class="s-fold" :aria-expanded="String(unfolded.has(part.at))" @click="fold(part.at)">{{ part.said }}<svg class="chev" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l5 4-5 4z" fill="currentColor" /></svg></button>
          <template v-if="!unfolded.has(part.at)">
            <template v-for="i in part.failed" :key="i"><span class="sep"> · </span><Step :d="group.deeds[i]" @more="toggle(i)" /></template>
          </template>
        </template>
        <Step v-else :d="group.deeds[part.single]" @more="toggle(part.single)" />
      </template>
    </span>
    <template v-for="(part, k) in parts" :key="k">
      <ul v-if="part.items && unfolded.has(part.at)" class="unfolded">
        <Step v-for="i in part.items" :key="i" tag="li" :d="group.deeds[i]" @more="toggle(i)" />
      </ul>
    </template>
    <div v-if="open !== null" class="detail">{{ group.deeds[open].detail }}</div>
  </div>
</template>

<style scoped>
.head{margin-right:0}
.item.more{cursor:pointer}
.item.more:hover{text-decoration:underline dotted}
.detail{margin:var(--space-4) 0 0 14px;white-space:pre-wrap;overflow-wrap:anywhere}
</style>
