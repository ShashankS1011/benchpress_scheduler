<script setup lang="ts">
// R-CAL-02 (ux spec 44 section 6.9 "Calendar choice"): after connecting Google Calendar the host ticks the
// calendars that block time on the booking page and picks the one that receives new bookings. A UiForm saved through
// integrations.set_calendar_selection, which returns the refreshed card (emitted as `saved`). "Saved" shows beside the
// button (cal-saved) until the next change; no toast (section 10, row 10). Shown only for a connected card that lists
// calendars. The destination stays a radio group (UiRadioGroup), not a select: the calendars are few, all are seen at
// once, and qa/e2e/tests/fix2-fe2.spec.ts picks it by role radio.
import { computed, ref, watch } from 'vue'
import { UiButton, UiCheckbox, UiForm, UiRadioGroup } from '@/components/ui'
import { __ } from '@/i18n'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import type { CardCalendar } from './state'

const props = defineProps<{ provider: string; calendars: CardCalendar[] }>()
const emit = defineEmits<{ saved: [card: any] }>()

const blocks = ref<Record<string, boolean>>({})
const dest = ref<string>('')
const saving = ref(false)
const error = ref('')
const saved = ref(false)

function reset() {
  blocks.value = Object.fromEntries(props.calendars.map((c) => [c.id, !!c.check_conflicts]))
  dest.value = props.calendars.find((c) => c.is_destination)?.id || ''
  error.value = ''
}
watch(() => props.calendars, reset, { immediate: true, deep: true })

const dirty = computed(
  () =>
    props.calendars.some((c) => !!c.check_conflicts !== !!blocks.value[c.id]) ||
    dest.value !== (props.calendars.find((c) => c.is_destination)?.id || ''),
)
watch(dirty, (d) => {
  if (d) saved.value = false
})
const destOptions = computed(() => props.calendars.map((c) => ({ value: c.id, label: c.name })))

async function save() {
  saving.value = true
  error.value = ''
  try {
    const card = await api.post('integrations.set_calendar_selection', {
      provider: props.provider,
      calendars: props.calendars.map((c) => ({ id: c.id, check_conflicts: blocks.value[c.id] ? 1 : 0, is_destination: dest.value === c.id ? 1 : 0 })),
    })
    emit('saved', card)
    saved.value = true
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <UiForm :summary="false" class="grid gap-4 border-t border-line pt-4" :data-testid="'cal-select-' + provider" @submit="save">
    <fieldset class="m-0 grid gap-1 border-0 p-0">
      <legend class="text-sm font-medium text-ink">{{ __('Calendars to check for busy time') }}</legend>
      <p class="mb-1 text-sm text-ink-2">{{ __('Events on ticked calendars block your booking page. Untick a shared or family calendar to ignore it.') }}</p>
      <UiCheckbox v-for="c in calendars" :key="c.id" v-model="blocks[c.id]" :label="c.name" data-testid="cal-check" />
    </fieldset>
    <UiRadioGroup v-model="dest" :options="destOptions" :label="__('Add new bookings to')" :name="'dest-' + provider" data-testid="cal-destination" />
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
      <UiButton type="submit" variant="primary" :label="__('Save calendars')" :loading="saving" :disabled="!dirty" data-testid="cal-save" />
      <p role="status" aria-live="polite" class="min-w-0 text-sm">
        <span v-if="error" class="inline-flex items-start gap-1.5 font-medium text-danger" data-testid="cal-error"
          ><span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span>{{ __('Not saved. {0}', [error]) }}</span
        >
        <span v-else-if="saved" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="cal-saved"
          ><span class="lucide-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span
        >
      </p>
    </div>
  </UiForm>
</template>
