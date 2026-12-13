<script setup lang="ts">
// The rows of the dashboard timeline (44-ux-spec.md section 2.5; DESIGN.md Rulings, Dashboard). One row per booking
// (group bookings of one slot share a row): the time column (start, then end, tabular), a rail with a dot in the
// event type's colour (it only helps tell event types apart; the title says which one), the title, the invitee and
// the place ("with {0}" names the host for an admin), and a quiet "Open" link to the booking sheet. `pending` rows end
// in Accept and Decline instead (the page acts on the events). `showDate` adds the day under the time (To answer).
// Times are in the host's zone; the page shows the zone once above the list (zone-note).
import { computed } from 'vue'
import { UiButton, UiLink } from '@/components/ui'
import { __, plural } from '@/i18n'
import { fmt, groupBySlot } from '@/lib/when'

export interface BookingRow {
  uid: string
  status: string
  event_title: string
  color: string
  kind: string
  start: string
  end: string
  invitee_name: string
  invitee_email?: string
  hosts: string[]
  location_type: string
}

const props = defineProps<{ rows: BookingRow[]; showDate?: boolean; pending?: boolean; busyUid?: string | null; showHost?: boolean }>()
defineEmits<{ accept: [row: BookingRow]; decline: [row: BookingRow] }>()

const time = (iso: string) => fmt(iso, { hour: 'numeric', minute: '2-digit' })
const dayShort = (iso: string) => fmt(iso, { weekday: 'short', day: 'numeric', month: 'short' })
const dayLong = (iso: string) => fmt(iso, { weekday: 'long', day: 'numeric', month: 'long' })
const grouped = computed(() => groupBySlot(props.rows as never[]) as (BookingRow & { more: BookingRow[] })[])

const PLACES: Record<string, () => string> = {
  jitsi: () => __('Jitsi video call'),
  'google meet': () => __('Google Meet'),
  'custom link': () => __('Video call link'),
  custom: () => __('Video call link'),
  phone: () => __('Phone call'),
  'in person': () => __('In person'),
}
const place = (r: BookingRow) => (PLACES[(r.location_type || '').toLowerCase()] || (() => r.location_type || ''))()
const when = (r: BookingRow) => `${dayLong(r.start)} ${time(r.start)}`
</script>

<template>
  <ul class="flex flex-col gap-3" data-c="BookingMiniList">
    <li
      v-for="r in grouped"
      :key="r.uid"
      class="grid min-h-14 grid-cols-[4rem_1rem_minmax(0,1fr)_auto] gap-x-2 sm:grid-cols-[5.5rem_1rem_minmax(0,1fr)_auto]"
      :data-testid="'booking-row-' + r.uid"
    >
      <div class="pt-0.5 tabular-nums">
        <p class="text-sm font-semibold text-ink">{{ time(r.start) }}</p>
        <p class="text-sm text-ink-2">{{ time(r.end) }}</p>
        <p v-if="showDate" class="text-xs text-ink-2">{{ dayShort(r.start) }}</p>
      </div>
      <div class="relative flex justify-center" aria-hidden="true">
        <span class="absolute inset-y-0 w-px bg-line"></span>
        <span class="relative mt-2 size-2 rounded-full ring-2 ring-paper-2" :style="{ backgroundColor: r.color || undefined }"></span>
      </div>
      <div class="min-w-0 pt-0.5">
        <p class="break-words text-sm font-medium text-ink">{{ r.event_title }}</p>
        <p class="break-words text-sm text-ink-2" data-testid="row-invitee">
          {{ r.invitee_name }}<template v-if="r.more.length">{{ ' ' + __('and {0} more', [r.more.length]) }}</template
          ><template v-if="place(r)">{{ ', ' + place(r) }}</template>
        </p>
        <p v-if="showHost && r.hosts?.length" class="break-words text-sm text-ink-2">{{ __('with {0}', [r.hosts.join(', ')]) }}</p>
        <p v-if="r.more.length" class="text-sm tabular-nums text-ink-2" data-testid="seat-count">
          {{ plural(r.more.length + 1, '{0} seat booked', '{0} seats booked') }}
        </p>
        <div v-if="pending" class="mt-2 flex flex-wrap items-center gap-2">
          <UiButton
            variant="secondary"
            size="sm"
            :label="__('Accept')"
            :aria-label="__('Accept {0}, {1}', [r.event_title, when(r)])"
            :loading="busyUid === r.uid"
            :disabled="!!busyUid && busyUid !== r.uid"
            :data-testid="'accept-' + r.uid"
            @click="$emit('accept', r)"
          />
          <UiButton
            variant="quiet"
            size="sm"
            :label="__('Decline')"
            :aria-label="__('Decline {0}, {1}', [r.event_title, when(r)])"
            :disabled="busyUid === r.uid"
            :data-testid="'decline-' + r.uid"
            @click="$emit('decline', r)"
          />
        </div>
      </div>
      <div class="pt-0.5">
        <UiLink
          :to="'/bookings/' + r.uid"
          standalone
          class="min-w-6 justify-end text-sm"
          :aria-label="__('Open {0}, {1} {2}', [r.event_title, dayLong(r.start), time(r.start)])"
          :data-testid="'booking-open-' + r.uid"
          >{{ __('Open') }}</UiLink
        >
      </div>
    </li>
  </ul>
</template>
