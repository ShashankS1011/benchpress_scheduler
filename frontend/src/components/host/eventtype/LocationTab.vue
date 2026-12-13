<script setup lang="ts">
// Location tab (44-ux-spec.md section 6.2). Jitsi works with no setup. Google Meet stays off
// ("Connect first") until the server says the caller can use them (integrations.get_location_options). While the
// workspace waits for a Scheduler admin to add the Google keys (host.get_setup_state `calendar_keys`), they
// say so instead, without naming anyone (section 3.6, D-30). A link opens Integrations.
import { settingsTo } from '@/lib/settingsLink'
import { __ } from '@/i18n'
import { computed } from 'vue'
import { UiInput, UiLink, UiRadioGroup, UiSelect } from '@/components/ui'
import { isWaitingOn } from '@/stores/setup'
import { isProviderLocation, needsValue, type EventTypeForm, type FieldErrors, type LocationType } from './model'

export interface LocationOption {
  type: string
  selectable: boolean
  reason?: string
}
const props = defineProps<{ form: EventTypeForm; errors: FieldErrors; options: LocationOption[]; optionsError?: boolean }>()

const META: Record<LocationType, { label: string; help: string; icon: string; provider?: string }> = {
  Jitsi: { label: __('Jitsi video'), help: __('No setup needed.'), icon: 'lucide-video' },
  'Google Meet': { label: __('Google Meet'), help: __('A Meet link is added to each booking.'), icon: 'lucide-video', provider: 'Google' },
  'In person': { label: __('In person'), help: __('Meet at an address.'), icon: 'lucide-map-pin' },
  Phone: { label: __('Phone call'), help: __('You or the invitee calls.'), icon: 'lucide-phone' },
  'Custom link': { label: __('Custom link'), help: __('Paste a link to any meeting room.'), icon: 'lucide-link' },
}
const ORDER: LocationType[] = ['Jitsi', 'Google Meet', 'In person', 'Phone', 'Custom link']

const waitingKeys = computed(() => isWaitingOn('calendar_keys'))
function selectable(t: LocationType): boolean {
  if (!isProviderLocation(t)) return true
  return !!props.options.find((o) => o.type === t)?.selectable
}
const radio = computed(() =>
  ORDER.map((t) => {
    const ok = selectable(t)
    const m = META[t]
    const waiting = !ok && waitingKeys.value
    return {
      value: t,
      label: m.label,
      help: ok
        ? m.help
        : waiting
          ? __('Connect first. Waiting for a Scheduler admin in your workspace to add the {0} keys.', [m.provider || ''])
          : __('Connect first.'),
      icon: m.icon,
      disabled: !ok,
      disabledReason: ok ? undefined : waiting ? undefined : __('Connect {0} on the Integrations page to use this.', [m.provider || '']),
    }
  }),
)
const anyBlocked = computed(() => ORDER.some((t) => !selectable(t)))
const valueLabel = computed(() => ({ 'Custom link': __('Meeting link'), Phone: __('Phone number or instructions'), 'In person': __('Address') })[props.form.location_type as string] || '')
const valuePlaceholder = computed(() => (props.form.location_type === 'Custom link' ? 'https://' : ''))
const fallbackOptions = [
  { value: 'None', label: __('No video link') },
  { value: 'Jitsi', label: __('Use Jitsi video') },
]
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="tab-location">
    <UiRadioGroup
      :model-value="form.location_type"
      :options="radio"
      variant="cards"
      :label="__('Where do you meet?')"
      :error="errors.location_type"
      data-testid="f-location"
      @update:model-value="(v: string) => (form.location_type = v as LocationType)"
    />
    <p v-if="optionsError" class="text-sm text-ink-2" role="status">{{ __('Could not check your connections. Google Meet stays off for now.') }}</p>
    <p v-if="anyBlocked && !waitingKeys" class="text-sm text-ink-2" data-testid="connect-note">
      {{ __('Google Meet needs a connection.') }}
      <UiLink :to="settingsTo('integrations')">{{ __('Open Integrations') }}</UiLink>
    </p>

    <UiInput
      v-if="needsValue(form.location_type)"
      v-model="form.location_value"
      :label="valueLabel"
      name="location_value"
      :placeholder="valuePlaceholder"
      :error="errors.location_value"
      maxlength="500"
      data-testid="f-location-value"
      autocomplete="off"
    />
    <UiSelect
      v-if="isProviderLocation(form.location_type)"
      v-model="form.fallback_location"
      :options="fallbackOptions"
      :label="__('If the video link cannot be created')"
      :help="__('Used when the provider does not answer in time.')"
      :error="errors.fallback_location"
      data-testid="f-fallback"
    />
  </div>
</template>
