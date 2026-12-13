<script setup lang="ts">
// "Ways in": one row per way, one switch each (design.md §5.2). A list, not UiTable, because the guard's refusal sits
// under its own row at full width (§5.6). The column words show above the rows from 640 px and are repeated in hidden
// text inside each cell; under 640 px a row restacks: name and switch, then the detail, then Edit.
// The last way wears "Only way in" before anyone clicks; a refused click keeps the switch on, shows the reason under
// the row (role alert) with a one-click way out, and focus stays on the switch.
import { __ } from '@/i18n'
import { UiBadge, UiButton, UiSwitch } from '@/components/ui'
import ProviderMark from '@/components/auth/ProviderMark.vue'
import type { WayRow } from './rows'

defineProps<{
  rows: WayRow[]
  busy: string
  refusal: { key: string; text: string } | null
  wayOut: { label: string; key: string } | null
}>()
const emit = defineEmits<{ toggle: [WayRow, boolean]; edit: [WayRow]; wayOut: [string] }>()
</script>

<template>
  <div data-testid="ways-list">
    <div class="hidden grid-cols-[minmax(0,1fr)_10rem_3.5rem_4rem] gap-4 border-b border-line pb-2 text-xs font-medium text-ink-2 sm:grid" aria-hidden="true">
      <span>{{ __('Way in') }}</span>
      <span>{{ __('New people') }}</span>
      <span>{{ __('On') }}</span>
      <span></span>
    </div>
    <ul class="divide-y divide-line">
      <li v-for="row in rows" :key="row.key" class="py-3" :data-testid="'way-' + row.key">
        <div class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 sm:grid-cols-[minmax(0,1fr)_10rem_3.5rem_4rem]">
          <div class="flex min-w-0 items-start gap-3">
            <span v-if="row.icon" class="mt-0.5 size-5 shrink-0 text-ink-2" :class="row.icon" aria-hidden="true"></span>
            <ProviderMark v-else :icon="row.mark" class="mt-0.5" />
            <div class="min-w-0">
              <p class="flex flex-wrap items-center gap-2 text-sm font-medium text-ink">
                <span class="min-w-0 truncate" :data-testid="'way-label-' + row.key">{{ row.label }}</span>
                <UiBadge v-if="row.only" tone="neutral" :label="__('Only way in')" :data-testid="'way-only-' + row.key" />
              </p>
              <p class="flex flex-wrap items-center gap-2 text-sm text-ink-2">
                <span v-if="row.detail">{{ row.detail }}</span>
                <UiBadge v-if="row.badge" :tone="row.badge.tone" :label="row.badge.label" />
              </p>
            </div>
          </div>
          <p class="order-3 col-span-2 text-sm text-ink-2 sm:order-none sm:col-span-1">
            <span v-if="row.newPeople"><span class="sr-only">{{ __('New people') }}: </span>{{ row.newPeople }}</span>
          </p>
          <div class="justify-self-end sm:justify-self-start">
            <UiButton v-if="row.needsKeys" size="sm" :label="__('Add keys')" :aria-label="__('Add keys for {0}', [row.label])" :data-testid="'way-keys-' + row.key" @click="emit('edit', row)" />
            <UiSwitch
              v-else
              :model-value="row.on"
              :disabled="!!busy"
              :aria-label="row.label"
              :aria-describedby="refusal?.key === row.key ? 'refusal-' + row.key : undefined"
              :data-testid="'way-switch-' + row.key"
              @update:model-value="(on: boolean) => emit('toggle', row, on)"
            />
          </div>
          <div class="order-4 col-span-2 sm:order-none sm:col-span-1">
            <UiButton
              v-if="row.editable && !row.needsKeys"
              size="sm"
              variant="quiet"
              :label="__('Edit')"
              :aria-label="__('Edit {0}', [row.label])"
              :data-testid="'way-edit-' + row.key"
              @click="emit('edit', row)"
            />
          </div>
        </div>
        <div
          v-if="refusal?.key === row.key"
          :id="'refusal-' + row.key"
          role="alert"
          class="mt-3 grid gap-2 rounded-control bg-danger-soft p-3 text-sm text-danger"
          data-testid="way-refusal"
        >
          <p class="flex items-start gap-2"><span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span>{{ refusal.text }}</p>
          <div v-if="wayOut && wayOut.key !== row.key">
            <UiButton size="sm" variant="quiet" :label="wayOut.label" data-testid="way-out" @click="emit('wayOut', wayOut.key)" />
          </div>
        </div>
      </li>
    </ul>
  </div>
</template>
