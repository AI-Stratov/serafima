<script setup>
import {reactive, watch} from 'vue';
import SGroup from '../components/SGroup.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SSegment from '../components/SSegment.vue';
import SMore from '../components/SMore.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';
import WORDS from '../words.json';

const {state, act} = useCabinet();
const LEVELS = ['ask', 'notify', 'allow'].map(l => [l, WORDS.level[l]]);
const picked = reactive({});
watch(() => state.overview, () => Object.keys(picked).forEach(k => delete picked[k]));
function setTrust(t, level) {
  picked[t.key] = level;
  act({act: 'set_trust', key: t.key, level}, 'Нет связи с сервером, доверие не изменено.').then(ok => {
    if (!ok) delete picked[t.key];
  });
}
</script>

<template>
  <SGroup title="Ступени" data-part>
    <p class="s-hint">Ступень задаётся для пары: что за действие и в какой работе, или для одного действия наружу словами: «переводи задачи в Jira сама», «снова спрашивай про это». Чего нет в списке, Сима делает только после твоего «Да»; роли сами наружу не пишут. После чтения чужого текста она спрашивает всегда, необратимое - тоже всегда. В фоне сама она делает только то, что ты разрешил для одного действия, и пишет об этом строкой в сводку. Ступень падает сама после твоего «Нет», а поднимаешь её ты: словами, здесь или кнопкой, когда Сима предложит.</p>
    <p v-if="!state.overview.trust.length" class="s-hint">Разрешений пока нет.</p>
    <SRows v-else>
      <SSetting v-for="t in state.overview.trust" :key="t.key" :data-hit="hit.trust(t)">
        {{ t.title }}
        <small v-if="t.irreversible">Необратимое: Сима всегда спрашивает.</small>
        <SMore><small>{{ t.key }}</small></SMore>
        <template v-if="!t.irreversible" #end><SSegment :options="LEVELS" :model-value="picked[t.key] ?? t.level" :aria-label="t.title" @update:model-value="v => setTrust(t, v)" /></template>
      </SSetting>
    </SRows>
  </SGroup>
  <SGroup title="Правила" data-part>
    <p v-if="!state.overview.rules.length" class="s-hint">Правил нет. Скажи Симе «всегда…» или «никогда…», и она предложит закрепить.</p>
    <SRows v-else>
      <SSetting v-for="(r, i) in state.overview.rules" :key="r" :data-hit="hit.rule(r)">
        {{ i + 1 }}. {{ r }}
        <template #end><Act :act="{act: 'drop_rule', text: r}" link confirm>Снять</Act></template>
      </SSetting>
    </SRows>
  </SGroup>
  <SGroup title="Критичное" data-part>
    <p v-if="!state.overview.critical.length" class="s-hint">Критичного нет. Скажи Симе, о каких событиях писать всегда (например, «про прод пиши всегда»), и она предложит закрепить: такие события срочные всегда и в дежурство будят.</p>
    <SRows v-else>
      <SSetting v-for="(w, i) in state.overview.critical" :key="w" :data-hit="hit.critical(w)">
        {{ i + 1 }}. {{ w }}
        <template #end><Act :act="{act: 'drop_critical', words: w}" link confirm>Снять</Act></template>
      </SSetting>
    </SRows>
  </SGroup>
  <SGroup title="Отклонённые" data-part>
    <p v-if="!(state.overview.refused || []).length" class="s-hint">За сутки ничего не отклонялось.</p>
    <SRows v-else>
      <SSetting v-for="r in state.overview.refused" :key="r.id" :data-hit="hit.refused(r)">
        {{ r.title }}
        <small>{{ r.at }}</small>
        <SMore><pre v-if="r.details">{{ r.details }}</pre><small>запрос #{{ r.id }}</small></SMore>
        <template #end><Act :act="{act: 'retry', id: r.id}">{{ WORDS.button.ask_again }}</Act></template>
      </SSetting>
    </SRows>
    <p class="s-hint">Твои «Нет» за сутки. «{{ WORDS.button.ask_again }}» задаст вопрос заново.</p>
  </SGroup>
</template>
