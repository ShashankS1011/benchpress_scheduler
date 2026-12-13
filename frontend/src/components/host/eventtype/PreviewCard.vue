<script setup lang="ts">
// "How invitees see it" (44-ux-spec.md section 6.2): the event type as the booking page will show it, updated as the
// host types. A picture, not a control: the times and the button are drawn, hidden from screen readers, and in the
// workspace colour as on the booking page (the tenant colour marks the selected time and the one primary button).
import { __, plural } from '@/i18n'
import { computed } from 'vue'
import { session } from '@/stores/session'
import { kindLabel, type EventTypeForm } from './model'

const props = defineProps<{ form: EventTypeForm }>()

const LOCATION: Record<string, string> = {
  Jitsi: __('Jitsi video'),
  'Custom link': __('Custom link'),
  Phone: __('Phone call'),
  'In person': __('In person'),
  'Google Meet': __('Google Meet'),
}
const meta = computed(() =>
  __('{0} min, {1}', [Number.isFinite(props.form.duration_minutes) ? props.form.duration_minutes : '…', LOCATION[props.form.location_type] || props.form.location_type]),
)
// Three sample times in the host's 12 or 24 hour format; the clock values are fixed, only their format follows the host.
const times = computed(() => {
  const h12 = (session.host?.time_format || session.settings?.time_format || '12h') !== '24h'
  return [
    [9, 0],
    [9, 30],
    [10, 0],
  ].map(([h, m]) => new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', hour: 'numeric', minute: '2-digit', hour12: h12 }).format(new Date(Date.UTC(2030, 0, 1, h, m))))
})
</script>

<template>
  <div class="rounded-surface border border-line bg-paper-2" data-testid="preview-card">
    <div class="flex flex-col gap-1 p-5">
      <p class="text-sm text-ink-2">{{ __('How invitees see it') }}</p>
      <h2 class="flex items-start gap-2 text-lg font-semibold text-ink">
        <span class="mt-2.5 size-2 shrink-0 rounded-full" :style="{ backgroundColor: form.color }" aria-hidden="true"></span>
        <span class="min-w-0 break-words">{{ form.title || __('Untitled') }}</span>
      </h2>
      <p class="text-sm tabular-nums text-ink-2">{{ meta }}</p>
      <p class="text-sm text-ink-2">{{ kindLabel(form.kind) }}</p>
      <p v-if="form.description" class="mt-2 line-clamp-4 whitespace-pre-line break-words text-sm text-ink">{{ form.description }}</p>
    </div>
    <div class="flex flex-col gap-3 border-t border-line p-5" data-testid="preview-slots">
      <p class="text-sm text-ink-2">{{ __('Invitees pick a time like this') }}</p>
      <div class="grid grid-cols-3 gap-2" aria-hidden="true">
        <span
          v-for="(t, i) in times"
          :key="t"
          class="rounded-control border px-2 py-1.5 text-center text-sm font-medium tabular-nums"
          :class="i === 1 ? 'border-accent bg-accent text-accent-ink' : 'border-edge text-ink'"
          >{{ t }}</span
        >
      </div>
      <span class="rounded-control bg-accent px-3 py-2 text-center text-sm font-semibold text-accent-ink" aria-hidden="true">{{ __('Confirm booking') }}</span>
      <p v-if="form.questions && form.questions.length" class="text-sm text-ink-2">
        {{ plural(form.questions.length, '{0} question before booking', '{0} questions before booking') }}
      </p>
    </div>
  </div>
</template>
