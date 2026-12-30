<script setup lang="ts">
export type TrayIconName =
  | 'mic'
  | 'close'
  | 'send'
  | 'settings'
  | 'search'
  | 'back'
  | 'stack'
  | 'memory'
  | 'open'
  | 'reply'
  | 'snooze'
  | 'done'
  | 'more'
  | 'ask'
  | 'stop'
  | 'quiet'
  | 'offline'
  | 'check'
  | 'useful'
  | 'useful-marked'
  | 'adjust'
  | 'gitlab'
  | 'jira'
  | 'calendar'
  | 'sentry'
  | 'telegram'
  | 'confluence'
  | 'mail';

withDefaults(defineProps<{
  name: TrayIconName;
  size?: number;
}>(), {
  size: 16,
});
</script>

<template>
  <span
    v-if="name === 'gitlab' || name === 'jira' || name === 'calendar'"
    :class="['tray-source-mark', 'tray-source-mark--' + name]"
    :style="{width: size + 'px', height: size + 'px'}"
    aria-hidden="true"
  />
  <svg
    v-else
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    stroke-width="1.45"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <template v-if="name === 'mic'">
      <rect x="6" y="2.25" width="4" height="7" rx="2" />
      <path d="M4 7.75a4 4 0 0 0 8 0" />
      <path d="M8 11.75v2" />
    </template>
    <template v-else-if="name === 'close'">
      <path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" />
    </template>
    <template v-else-if="name === 'send'">
      <path d="M8 12.2V3.8" />
      <path d="M4.5 7.2L8 3.6l3.5 3.6" />
    </template>
    <template v-else-if="name === 'settings'">
      <g transform="scale(.6667)" stroke-width="1.85">
        <path d="m10.2 2.8 3.6 0 .5 2.4 1.6.8 2.3-.8 2.4 2.7-1.2 2.1.4 1.8 2 1.4-.9 3.5-2.4.2-1.3 1.3-.3 2.4-3.5.8-1.5-1.9-1.8-.3-2.1 1.1-2.7-2.4.8-2.3-.8-1.7-2.3-.5-.1-3.6 2.4-.6.9-1.6-.7-2.3 2.8-2.2 2.1 1.1 1.7-.5z" transform="translate(.8 .9) scale(.91)" />
        <circle cx="12" cy="12" r="3.3" />
      </g>
    </template>
    <template v-else-if="name === 'search'">
      <circle cx="6.6" cy="6.6" r="4.3" /><path d="m10 10 3.8 3.8" />
    </template>
    <template v-else-if="name === 'back'">
      <path d="m9.7 3.2-4.8 4.8 4.8 4.8" />
    </template>
    <template v-else-if="name === 'stack'">
      <path d="m2 5.1 6-3.2 6 3.2-6 3.2zM2 8l6 3.2L14 8M2 10.9l6 3.2 6-3.2" />
    </template>
    <template v-else-if="name === 'memory'">
      <path d="M2.4 3.3h3.2A2.4 2.4 0 0 1 8 5.7v7a3.3 3.3 0 0 0-2.7-1.1H2.4zM13.6 3.3h-3.2A2.4 2.4 0 0 0 8 5.7v7a3.3 3.3 0 0 1 2.7-1.1h2.9z" />
    </template>
    <template v-else-if="name === 'open'">
      <path d="M6.2 3.5H3.8a1.3 1.3 0 0 0-1.3 1.3v7.4a1.3 1.3 0 0 0 1.3 1.3h7.4a1.3 1.3 0 0 0 1.3-1.3V9.8" />
      <path d="M8.5 3.5h4v4M12.3 3.7L7 9" />
    </template>
    <template v-else-if="name === 'reply'">
      <path d="M6 5.2L3 8l3 2.8" />
      <path d="M3.3 8h6.2a3.5 3.5 0 0 1 3.5 3.5v1" />
    </template>
    <template v-else-if="name === 'snooze'">
      <circle cx="8" cy="8" r="5.3" />
      <path d="M8 5.2V8l2 1.3" />
    </template>
    <template v-else-if="name === 'done' || name === 'check'">
      <path d="M3.5 8.4l2.9 2.9 6.1-6.5" />
    </template>
    <template v-else-if="name === 'useful'">
      <circle cx="8" cy="8" r="6" />
      <path d="m5.2 8.1 1.8 1.8 3.9-4" />
    </template>
    <template v-else-if="name === 'useful-marked'">
      <path fill="currentColor" fill-rule="evenodd" stroke="none"
        d="M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1ZM4.3 8.4l2.8 2.8 4.9-5.1-1.1-1.1-3.8 4-1.7-1.7Z" />
    </template>
    <template v-else-if="name === 'adjust'">
      <path d="M2 4.8h5m3.8 0H14M2 11.2h1.7m3.8 0H14" />
      <circle cx="8.9" cy="4.8" r="1.9" />
      <circle cx="5.6" cy="11.2" r="1.9" />
    </template>
    <template v-else-if="name === 'more'">
      <circle cx="4" cy="8" r="0.8" fill="currentColor" stroke="none" />
      <circle cx="8" cy="8" r="0.8" fill="currentColor" stroke="none" />
      <circle cx="12" cy="8" r="0.8" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="name === 'ask'">
      <path d="M3.2 4.2a1.7 1.7 0 0 1 1.7-1.7h6.2a1.7 1.7 0 0 1 1.7 1.7v4.6a1.7 1.7 0 0 1-1.7 1.7H7l-2.6 2.2v-2.2h.5a1.7 1.7 0 0 1-1.7-1.7V4.2z" />
    </template>
    <template v-else-if="name === 'stop'">
      <rect x="4.5" y="4.5" width="7" height="7" rx="1.4" fill="currentColor" stroke="none" />
    </template>
    <template v-else-if="name === 'offline'">
      <g transform="scale(.6667)" stroke-width="1.65">
        <path d="M2.6 8.5c.8-.7 2.3-1.5 3.4-1.9M10.2 5.3a15 15 0 0 1 11.2 3.2M6 12.2c1.3-1 2.6-1.5 4-1.7m4.6.3c1.3.3 2.5.9 3.5 1.5m-9 3.6a4.6 4.6 0 0 1 5.9 0M3 3l18 18" />
        <circle cx="12" cy="19.2" r="1" fill="currentColor" />
      </g>
    </template>
    <template v-else-if="name === 'quiet'">
      <path d="M11.6 9.8A4.6 4.6 0 0 1 6.2 4.4a4.6 4.6 0 1 0 5.4 5.4z" />
    </template>
    <template v-else-if="name === 'confluence'">
      <path d="M8 2.6l4.8 4.8-4.8 4.8-4.8-4.8z" />
      <path d="M5.8 7.4L8 9.6l2.2-2.2" />
    </template>
    <template v-else-if="name === 'sentry'">
      <path d="M8 3l5 9.2H3z" />
      <path d="M8 6.8v2.6" />
    </template>
    <template v-else-if="name === 'telegram'">
      <path d="M13 3.2L2.8 7.3l3.6 1.3 1.4 3.9 2.1-2.5 2.6 1.8z" />
    </template>
    <template v-else-if="name === 'mail'">
      <rect x="2.6" y="4" width="10.8" height="8" rx="1.5" />
      <path d="M3.2 5l4.8 3.6L12.8 5" />
    </template>
  </svg>
</template>

<style scoped>
.tray-source-mark {
  display: inline-block;
  flex: none;
  vertical-align: middle;
  background-color: currentColor;
  mask: var(--source-mask) center / contain no-repeat;
}
.tray-source-mark--gitlab { --source-mask: url('./source-icons/gitlab.svg'); }
.tray-source-mark--jira { --source-mask: url('./source-icons/jira.svg'); }
.tray-source-mark--calendar { --source-mask: url('./source-icons/calendar.svg'); }
</style>
