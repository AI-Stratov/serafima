<script setup lang="ts">
import {computed} from 'vue';
import MailCalendarSettingsSection from './MailCalendarSettingsSection.vue';
import SentrySettingsSection from './SentrySettingsSection.vue';
import TelegramSettingsSection from './TelegramSettingsSection.vue';
import {formatError} from './errors';
import type {SourcesStatus} from './types';
import type {WorkSourcesActions} from './workSourcesTypes';

const props = defineProps<{
  section: 'sentry' | 'mail_calendar' | 'telegram';
  sources: SourcesStatus;
  actions: WorkSourcesActions;
  serverId?: string;
}>();

const sentryError = computed(() =>
  props.sources.sentry && !props.sources.sentry.available
    ? formatError(props.sources.sentry.error || 'Не удалось загрузить настройки Sentry')
    : undefined,
);

const mailCalendarError = computed(() =>
  props.sources.mail_calendar && !props.sources.mail_calendar.available
    ? formatError(
        props.sources.mail_calendar.error || 'Не удалось загрузить настройки почты и календаря',
      )
    : undefined,
);

const telegramError = computed(() =>
  props.sources.telegram && 'error' in props.sources.telegram
    ? formatError(props.sources.telegram.error)
    : undefined,
);

const telegramSource = computed(() => {
  const raw = props.sources.telegram;
  if (!raw || 'error' in raw) {
    return null;
  }
  return raw;
});
</script>

<template>
  <SentrySettingsSection
    v-if="section === 'sentry' && sources.sentry"
    :key="`sentry-${serverId ?? ''}`"
    :source="sources.sentry"
    :load-error="sentryError"
    :save="actions.saveSentry"
    :remove-token="actions.removeSentryToken"
    :check="actions.checkSentry"
    :poll-now="actions.pollSentryNow"
  />

  <MailCalendarSettingsSection
    v-if="section === 'mail_calendar' && sources.mail_calendar"
    :key="`mail-cal-${serverId ?? ''}`"
    :source="sources.mail_calendar"
    :load-error="mailCalendarError"
    :save="actions.saveMailCalendar"
    :remove-secret="actions.removeMailCalendarSecret"
    :check="actions.checkMailCalendar"
    :poll-now="actions.pollMailCalendarNow"
  />

  <TelegramSettingsSection
    v-if="section === 'telegram' && sources.telegram"
    :key="`telegram-full-${serverId ?? ''}`"
    :source="telegramSource"
    :load-error="telegramError"
    :save="actions.saveTelegramFull"
    :remove-session="actions.removeTelegramSession"
    :check="actions.checkTelegram"
    :poll-now="actions.pollTelegramNow"
  />
</template>
