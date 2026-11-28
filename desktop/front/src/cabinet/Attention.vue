<script setup>
import {computed, ref, watch} from 'vue';
import SGroup from '../components/SGroup.vue';
import SRows from '../components/SRows.vue';
import SSetting from '../components/SSetting.vue';
import SField from '../components/SField.vue';
import SButton from '../components/SButton.vue';
import STally from '../components/STally.vue';
import SMore from '../components/SMore.vue';
import Limits from './Limits.vue';
import {useCabinet} from './store.js';
import {hit} from './search.js';
import {when} from './words.js';

const {state, act, flash} = useCabinet();
const DAY = {urgent: 0, asked: 0, digest: 0, silent: 0, rows: []};
const PLATFORM = {asks: 0, asks_per_day: 0};
const s = computed(() => state.overview.schedule);
const day = computed(() => state.overview.day || DAY);
const today = computed(() => {
  const l = state.overview.platform || PLATFORM;
  const d = day.value;
  return [[`${l.asks} из ${l.asks_per_day}`, 'обращений к тебе'], [d.urgent, 'срочных'], [d.asked, 'вопросов с кнопкой'], [d.digest, 'строк в сводке'], [d.silent, 'промолчала']];
});
const norm = computed(() => (state.overview.limits || []).some(l => l.key === 'interruptions'));

const fields = ref(['', '', '', '']);
watch(() => s.value && `${s.value.work}|${s.value.sleep}`, () => {
  if (!s.value) return;
  const [workFrom, workTo] = (s.value.work || '-').split('-');
  const [bed, wake] = (s.value.sleep || '-').split('-');
  fields.value = [workFrom, workTo, bed, wake];
}, {immediate: true});

function hhmm(v) {
  const m = String(v || '').trim().match(/^(\d{1,2})(?::?(\d{2}))?$/);
  if (!m || +m[1] > 23 || +(m[2] || 0) > 59) return String(v || '').trim();
  return `${m[1].padStart(2, '0')}:${m[2] || '00'}`;
}

function tidy(i) {
  fields.value[i] = hhmm(fields.value[i]);
}

function save() {
  fields.value = fields.value.map(hhmm);
  const [a, b, c, d] = fields.value;
  if (fields.value.some(v => v && !/^([01]\d|2[0-3]):[0-5]\d$/.test(v))) return flash('Время - по 24 часа, вроде 09:00 или 23:30.', true);
  if (!a || !b) return flash('Укажи, когда начинается и кончается рабочий день.', true);
  if (!c !== !d) return flash('Для сна укажи и когда ложишься, и когда встаёшь, или оставь оба поля пустыми.', true);
  act({act: 'set_schedule', work: `${a}-${b}`, sleep: c && d ? `${c}-${d}` : ''}, 'Нет связи с сервером, расписание не сохранено.');
}
</script>

<template>
  <SGroup title="Расписание" data-part>
    <SRows v-if="s">
      <SSetting v-for="l in s.lines" :key="l.label" :data-hit="hit.schedule(l)" :value="l.value" :caption="l.note">{{ l.label }}</SSetting>
      <SSetting>
        Часы работы и сна
        <template #end>
          <form class="s-inset s-schedule" @submit.prevent="save">
            <label>Работа с</label><SField v-model="fields[0]" inputmode="numeric" maxlength="5" placeholder="00:00" @blur="tidy(0)" />
            <label>до</label><SField v-model="fields[1]" inputmode="numeric" maxlength="5" placeholder="00:00" @blur="tidy(1)" />
            <label>Сон с</label><SField v-model="fields[2]" inputmode="numeric" maxlength="5" placeholder="00:00" @blur="tidy(2)" />
            <label>до</label><SField v-model="fields[3]" inputmode="numeric" maxlength="5" placeholder="00:00" @blur="tidy(3)" />
            <SButton type="submit">Сохранить</SButton>
          </form>
        </template>
      </SSetting>
    </SRows>
    <p class="s-hint">Пустой сон - обычные 23:00-08:00. Выходные и одну ночь не здесь, а словами: «по выходным сплю до 10», «сегодня лягу в три».</p>
  </SGroup>
  <SGroup title="Сегодня" data-part>
    <p class="s-hint">Сегодня, по своей инициативе:</p>
    <STally :cells="today" />
  </SGroup>
  <SGroup v-if="norm" title="Норма обращений" data-part><Limits :keys="['interruptions']" /></SGroup>
  <SGroup title="Промолчала" data-part>
    <p v-if="!day.rows.length" class="s-hint">Сегодня Сима ни о чём не промолчала.</p>
    <SRows v-else>
      <SSetting v-for="r in [...day.rows].reverse()" :key="`${r.at}|${r.source}|${r.what}`" :data-hit="hit.silent(r)">
        {{ when(r.at) }} · {{ r.reason }} · {{ r.source }}
        <small v-if="r.text">{{ r.text }}</small>
        <SMore><small class="foreign">чужое</small><pre>{{ r.what }}</pre></SMore>
      </SSetting>
    </SRows>
  </SGroup>
</template>
