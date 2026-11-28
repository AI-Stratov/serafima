<script setup>
import {computed} from 'vue';
import SGroup from '../components/SGroup.vue';
import SCard from '../components/SCard.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SMore from '../components/SMore.vue';
import Protocol from './Protocol.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';
import WORDS from '../words.json';

const {state, opened, fold} = useCabinet();
const protocols = computed(() => state.overview.protocols || []);
const own = computed(() => protocols.value.filter(p => p.kind !== 'builtin'));
const builtin = computed(() => protocols.value.filter(p => p.kind === 'builtin'));
const yes = v => v ? 'да' : 'нет';
const BUTTONS = {
  trial: [['Закрепить', 'pinned'], ['Затихнуть', 'quiet']],
  active: [['Закрепить', 'pinned'], ['Затихнуть', 'quiet']],
  quiet: [['Включить', 'trial'], ['Закрепить', 'pinned']],
  pinned: [['Снять', 'active']],
};
const roleButtons = r => r.triggers.length ? BUTTONS[r.status] || [] : [];
</script>

<template>
  <SGroup title="Протоколы" data-part>
    <SRows v-if="own.length"><Protocol v-for="p in own" :key="p.name" :p="p" /></SRows>
    <SGroup v-if="builtin.length" title="Вшитые" fold :open="opened('Вшитые')" @update:open="on => fold('Вшитые', on)">
      <SRows><Protocol v-for="p in builtin" :key="p.name" :p="p" /></SRows>
    </SGroup>
    <p class="s-hint">Что Сима делает сама и когда. Всё это меняется и словами: «присылай бриф в 10», «сводку в 9 и в 16», «утром робот пусть молчит».</p>
  </SGroup>
  <SGroup title="Навыки" data-part>
    <SRows v-if="state.overview.skills.length">
      <SSetting v-for="s in state.overview.skills" :key="s.id" :data-hit="hit.skill(s)" :value="s.schedule">
        {{ s.name }}
        <small v-if="s.description">{{ s.description }}</small>
        <SMore label="Текст"><pre>{{ s.text }}</pre></SMore>
      </SSetting>
    </SRows>
    <p class="s-hint">Навыки правятся разговором: «присылай бриф в 10», «верни как было».</p>
  </SGroup>
  <SGroup title="Роли" data-part>
    <p class="s-hint">Роль берёт работу по своим поводам и сама тебе не пишет: её отчёт проверяет приёмщик, а сказать ли тебе, решает Сима. Пробная становится активной, когда приёмщик принимает её отчёты или ты говоришь о её сообщениях «нужно»; активная затихает, когда пользы мало. Закреплённая не затихает. Роли правятся разговором.</p>
    <p v-if="!(state.overview.roles || []).length" class="s-hint">Ролей нет.</p>
    <SCard v-for="r in state.overview.roles || []" :key="r.id" :data-hit="hit.role(r)" :title="r.name" :caption="`${r.triggers.length ? r.word : 'по вызову'}${r.place ? ` · ${r.place}` : ''}`">
      <div>{{ r.description }}</div>
      <template v-if="r.triggers.length">
        <small>{{ r.counts }}</small>
        <small>{{ r.last ? `Последняя: ${r.last}` : 'Попыток ещё не было.' }}</small>
      </template>
      <SMore v-if="r.triggers.length || r.text">
        <small v-if="r.triggers.length">Поводы: {{ r.triggers.join(', ') }}</small>
        <template v-if="r.text"><small>Инструкция</small><pre>{{ r.text }}</pre></template>
      </SMore>
      <template v-if="roleButtons(r).length" #actions>
        <Act v-for="[label, status] in roleButtons(r)" :key="status" :act="{act: 'set_role', id: r.id, status}" confirm>{{ label }}</Act>
      </template>
    </SCard>
  </SGroup>
  <SGroup title="Подключения" data-part>
    <p v-if="!state.overview.connectors.length" class="s-hint">Подключений нет. Скажи Симе «подключи…».</p>
    <SRows v-else>
      <SSetting v-for="c in state.overview.connectors" :key="c.id" :data-hit="hit.connector(c)">
        {{ c.name }}
        <small v-if="c.error" class="warn">{{ c.error }}</small>
        <small v-else>{{ c.write ? WORDS.access.write : WORDS.access.read }} · прод: {{ yes(c.prod) }} · наблюдение: {{ yes(c.watch) }} · секрет: {{ c.secret ? 'есть' : 'нет' }}</small>
        <SMore><small>{{ c.id }} · {{ c.kind }}</small></SMore>
      </SSetting>
    </SRows>
  </SGroup>
</template>
