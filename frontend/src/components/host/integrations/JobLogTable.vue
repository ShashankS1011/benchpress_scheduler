<script setup lang="ts">
// Activity log rows (ux spec 44 section 6.10) on UiTable: When (tabular), Provider, Booking (a quiet link to the
// booking), Status (a badge with the word, never colour alone), Reason (wraps), attempts, and Retry on failed rows.
// Under 640 px UiTable restacks each row: the status leads the first line with Retry beside it, then the time, the
// provider, the booking and the reason, each with its column name.
// Words, not stored keys (T-52; 47 host 3, 48 M7): the provider column names the service ("Google Calendar",
// "Email to the invitee" when the row says who; "Calendar" when no account was linked) and its second line
// is the event ("Booking created"). The reason starts with a capital; a bare HTTP answer reads "Answered 200". An
// internal mail queue reference and a webhook receiver's body on a delivered row are not shown. The Action column
// shows only when a row on the page can be retried.
import { computed } from 'vue'
import { UiBadge, UiButton, UiLink, UiTable, type UiColumn } from '@/components/ui'
import { __, plural } from '@/i18n'
import { PART_LABEL, PROVIDER_NAME, relativeTime } from './state'

export interface JobRow {
  name: string
  kind: string
  provider: string
  action: string
  booking_uid: string
  status: string
  reason: string
  attempts: number
  response_code: number
  response_excerpt: string
  modified: string
  /** Mail rows: who the email went to ('invitee' or 'host'), when the server sends it. */
  audience?: string
}

const props = defineProps<{ rows: JobRow[]; busy: string | null }>()
const emit = defineEmits<{ retry: [JobRow] }>()

// The status word shows translated (server values: Queued, Running, Retrying, Sending, Sent, Failed, Dead, Skipped);
// the tone and icon only repeat it.
const TONE: Record<string, string> = {
  Sent: 'success',
  Failed: 'danger',
  Dead: 'danger',
  Retrying: 'warning',
  Sending: 'info', // handed to the mail server, not confirmed sent yet (R-05)
  Queued: 'info',
  Running: 'info',
  Skipped: 'neutral',
}
const ICON: Record<string, string> = {
  Sent: 'lucide-check',
  Failed: 'lucide-circle-alert',
  Dead: 'lucide-circle-alert',
  Retrying: 'lucide-rotate-cw',
}
const canRetry = (r: JobRow) => r.status === 'Failed' || r.status === 'Dead'
const COLUMNS = computed<UiColumn[]>(() => [
  { key: 'status', label: __('Status'), primary: true },
  { key: 'modified', label: __('When'), num: true },
  { key: 'provider', label: __('Provider') },
  { key: 'booking_uid', label: __('Booking') },
  { key: 'reason', label: __('Reason') },
  ...(props.rows.some(canRetry) ? [{ key: 'actions', label: __('Action'), action: true }] : []),
])
const when = (r: JobRow) => relativeTime(r.modified)
const exact = (r: JobRow) => {
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(r.modified) ? r.modified : String(r.modified || '').replace(' ', 'T') + 'Z')
  return Number.isNaN(t) ? r.modified : new Intl.DateTimeFormat(document.documentElement.lang || undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(t)
}
// The service in words. A job with no linked account reports only its kind ("calendar"): it reads "Calendar".
const KIND_PART: Record<string, string> = { calendar: 'Calendar', meeting: 'Meeting' }
const providerName = (r: JobRow) => {
  const kind = (r.kind || '').toLowerCase()
  if (kind === 'mail') return r.audience === 'host' ? __('Email to the host') : r.audience === 'invitee' ? __('Email to the invitee') : __('Email')
  if (kind === 'webhook') return __('Webhook')
  const p = (r.provider || '').toLowerCase()
  const name = PROVIDER_NAME[p]
  const part = KIND_PART[kind] || PART_LABEL[kind]
  if (!name) return part ? __(part) : __(PART_LABEL[p] || r.provider || r.kind)
  if (!part) return __(name)
  // Google's meeting product is called Meet, not "Google Meeting".
  return p === 'google' && kind === 'meeting' ? __('Google Meet') : __('{0} {1}', [__(name), __(part)])
}
const EVENT: Record<string, string> = {
  created: 'Booking created',
  rescheduled: 'Booking rescheduled',
  cancelled: 'Booking cancelled',
  pending: 'Booking requested',
  reminder: 'Reminder',
  test: 'Test',
}
const eventOf = (r: JobRow) => (EVENT[r.action] ? __(EVENT[r.action]) : '')
const capital = (t: string) => (t ? t.charAt(0).toLocaleUpperCase() + t.slice(1) : '')
const reasonOf = (r: JobRow) => capital(r.reason || '') || (r.response_code ? __('Answered {0}', [r.response_code]) : '')
// The mail queue reference is an internal id; a webhook receiver's body on a delivered row is its own noise.
const QUEUE_REF = /^Email Queue \S+$/
const excerptOf = (r: JobRow) => {
  const t = (r.response_excerpt || '').trim()
  if (!t || QUEUE_REF.test(t)) return ''
  if ((r.kind || '').toLowerCase() === 'webhook' && r.status === 'Sent') return ''
  return t === reasonOf(r) ? '' : t
}
</script>

<template>
  <UiTable :columns="COLUMNS" :rows="rows" row-key="name" :caption="__('Integration activity')" :row-testid="(r: JobRow) => 'job-' + r.name">
    <template #cell-status="{ row }">
      <UiBadge :tone="TONE[row.status] || 'neutral'" :icon="ICON[row.status]" :label="__(row.status)" :data-status="row.status" data-testid="job-status" />
      <span v-if="row.attempts > 1" class="ms-2 text-sm tabular-nums text-ink-2">{{ plural(row.attempts, '{0} attempt', '{0} attempts') }}</span>
    </template>
    <template #cell-modified="{ row }"><time class="tabular-nums" :datetime="row.modified" :title="exact(row)">{{ when(row) }}</time></template>
    <template #cell-provider="{ row }">
      <span class="font-medium text-ink" data-testid="job-provider">{{ providerName(row) }}</span>
      <span v-if="eventOf(row)" class="block text-sm text-ink-2" data-testid="job-event">{{ eventOf(row) }}</span>
    </template>
    <template #cell-booking_uid="{ row }">
      <UiLink v-if="row.booking_uid" :to="'/bookings/' + row.booking_uid" tone="muted" class="font-mono text-sm">{{ row.booking_uid }}</UiLink>
    </template>
    <template #cell-reason="{ row }">
      <span class="break-words text-sm" data-testid="job-reason">{{ reasonOf(row) }}</span>
      <span v-if="excerptOf(row)" class="block break-words text-sm text-ink-2" data-testid="job-excerpt">{{ excerptOf(row) }}</span>
    </template>
    <template #cell-actions="{ row }">
      <UiButton v-if="canRetry(row)" size="sm" icon="lucide-rotate-cw" :label="__('Retry')" :loading="busy === row.name" data-testid="job-retry" @click="emit('retry', row)" />
    </template>
  </UiTable>
</template>
