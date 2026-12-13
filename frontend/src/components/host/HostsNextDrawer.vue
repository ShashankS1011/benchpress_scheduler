<script setup lang="ts">
// "What hosts do next" (44-ux-spec.md section 3.4): the steps every host does after the admin has set up the
// workspace, in a UiDrawer from the inline end (400 px, full width below 640 px). Opened from the "Workspace is
// ready" row; Escape, the close button and "Close" close it, and focus goes back to the button that opened it.
import { UiButton, UiDrawer } from '@/components/ui'

const open = defineModel<boolean>('open', { required: true })
</script>

<template>
  <UiDrawer v-model:open="open" side="end" size="md" :title="__('What hosts do next')" data-testid="hosts-next-drawer">
    <p class="text-sm text-ink-2">
      {{ __('Each host signs in from their invitation email and does these steps. Their dashboard lists them under Get ready.') }}
    </p>
    <ol class="mt-5 flex flex-col gap-4">
      <li class="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 text-sm text-ink">
        <span class="text-ink-2 tabular-nums" aria-hidden="true">1</span>
        <span>{{ __('Set up their profile: name, photo and time zone, in Settings.') }}</span>
      </li>
      <li class="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 text-sm text-ink">
        <span class="text-ink-2 tabular-nums" aria-hidden="true">2</span>
        <span>{{ __('Set their weekly hours, in Availability.') }}</span>
      </li>
      <li class="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 text-sm text-ink">
        <span class="text-ink-2 tabular-nums" aria-hidden="true">3</span>
        <span>{{ __('Connect their calendar, in Integrations. This step appears once the Google keys are saved.') }}</span>
      </li>
      <li class="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 text-sm text-ink">
        <span class="text-ink-2 tabular-nums" aria-hidden="true">4</span>
        <span>{{ __('Create an event type, in Event types. A template fills every setting except the title.') }}</span>
      </li>
      <li class="grid grid-cols-[1.75rem_minmax(0,1fr)] gap-x-3 text-sm text-ink">
        <span class="text-ink-2 tabular-nums" aria-hidden="true">5</span>
        <span>{{ __('Share their link. People book on it without signing in.') }}</span>
      </li>
    </ol>
    <p class="mt-6 border-t border-line pt-4 text-sm text-ink-2">
      {{ __('If you take bookings too, use Make me a host in Settings, then do the same steps.') }}
    </p>
    <template #footer>
      <UiButton variant="secondary" :label="__('Close')" data-testid="hosts-next-close" @click="open = false" />
    </template>
  </UiDrawer>
</template>
