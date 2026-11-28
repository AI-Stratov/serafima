<script setup>
import {computed} from 'vue';
import SCard from '../components/SCard.vue';
import SMore from '../components/SMore.vue';
import Act from './Act.vue';
import {useCabinet} from './store.js';
import {size} from './words.js';

const {state} = useCabinet();
const b = computed(() => state.overview.backup);
</script>

<template>
  <template v-if="!b">
    <p class="s-hint">Копии не настроены.</p>
    <p class="s-hint">Сервер делает копии сам, когда в его конфиге есть раздел [backup]: куда класть копии и файл с паролем для шифрования.</p>
  </template>
  <template v-else>
    <SCard :title="b.last ? `Последняя копия ${b.last.at}, ${size(b.last.bytes)}` : 'Копий ещё не было'" :caption="`Где лежат: ${b.place}`">
      <small v-if="b.next && !b.running">Следующая: {{ b.next }}</small>
      <small v-if="b.failed" class="warn">Не удалась попытка {{ b.failed }}</small>
      <small v-if="b.running">Копия делается…</small>
      <template v-if="!b.running" #actions><Act :act="{act: 'backup_now'}">Сделать сейчас</Act></template>
    </SCard>
    <SCard v-if="!b.check" title="Проверки восстановлением ещё не было" />
    <SCard v-else :title="`Проверка восстановлением ${b.check.at}: ${b.check.ok ? 'прошла' : 'не прошла'}`" :caption="b.check.name">
      <small :class="{warn: !b.check.ok}">{{ b.check.what }}</small>
    </SCard>
    <p class="s-hint">Копия зашифрована паролем из файла на сервере: без пароля её не открыть, поэтому пароль стоит хранить и вне сервера. Раз в неделю свежая копия разворачивается во временную папку и читается как данные сервера.</p>
    <p v-if="(b.unknown || []).length" class="s-hint">В каталоге данных есть то, что в копию не входит и в перечне не названо: {{ b.unknown.join(', ') }}.</p>
    <SCard v-for="[title, rows] in [['Что входит в копию', b.parts || []], ['Чего в копии нет', b.left_out || []]]" :key="title">
      <SMore :label="title">
        <ul><li v-for="r in rows" :key="r.path"><b>{{ r.path }}</b> - {{ r.why }}</li></ul>
      </SMore>
    </SCard>
  </template>
</template>
