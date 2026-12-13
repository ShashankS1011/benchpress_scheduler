<script setup lang="ts">
// The booking side sheet (plan 40 S-06, ux spec 44 section 6.4): the child route /bookings/:uid as a UiDrawer from
// the inline end (400 px, full width below 640 px). Focus stays inside; Escape, Close and the backdrop go back to
// /bookings and focus returns to the row's Open link. Inside: status, when, invitee, host (and, for round robin, what
// assigned it), where, answers, attendance (past bookings), integrations and history, then the actions the status
// allows: Pending: Accept, Decline (and Reschedule, Cancel while it is upcoming); Confirmed and upcoming: Reschedule,
// Cancel booking. Decline and Cancel ask
// through UiAlertDialog (focus on the safe button, optional message of at most 500 characters, an error stays in the
// dialog). After an action the sheet reloads and a polite line (drawer-result) says what happened; no success toast
// (ux spec section 10 rows 1 and 2). Emits `changed` after any write so the list reloads.
// States: loading (a skeleton after a second), not found (404), forbidden (403), error, offline, ready.
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { UiAlertDialog, UiBadge, UiButton, UiDataState, UiDrawer, UiLink, UiSwitch, UiTextarea, failureState } from '@/components/ui'
import type { UiDataStatus } from '@/components/ui'
import ReschedulePicker from '@/components/host/ReschedulePicker.vue'
import { api } from '@/api'
import { __ } from '@/i18n'
import { errorCode, errorMessage } from '@/lib/errors'
import { dateTime, dayLong, hostZone, statusTone, timeRange, zoneAbbr } from '@/lib/when'
import { connection } from '@/stores/ui'
import { assignedByText } from '@/components/host/eventtype/model'

const emit = defineEmits<{ changed: [] }>()
const route = useRoute()
const router = useRouter()
const uid = computed(() => String(route.params.uid || ''))

const open = ref(true)
const loading = ref(true)
const error = ref<any>(null)
const data = ref<any>(null)
const busy = ref(false)
const actionError = ref('')
const noShowError = ref('')
const result = ref('')
const resultEl = ref<HTMLElement | null>(null)
const dialog = ref<'' | 'cancel' | 'decline' | 'reschedule'>('')
const message = ref('')

const b = computed(() => data.value?.booking || null)
const missing = computed(() => !data.value && error.value?.status === 404)
const state = computed<UiDataStatus>(() => {
  if (data.value) return 'ready'
  if (error.value) return failureState(error.value)
  return loading.value ? 'loading' : connection.offline ? 'offline' : 'loading'
})
const offline = computed(() => connection.offline)
const isFuture = computed(() => !!b.value && new Date(b.value.end).getTime() > Date.now())
// A past Confirmed booking can be marked as a no-show (and the mark undone) by anyone who can open it.
const canMarkNoShow = computed(() => !!b.value && ['Confirmed', 'Completed'].includes(b.value.status) && !isFuture.value)
const canRespond = computed(() => b.value?.status === 'Pending')
const canChange = computed(() => !!b.value && ['Confirmed', 'Pending'].includes(b.value.status) && isFuture.value)
const canReschedule = computed(() => canChange.value && b.value?.kind !== 'Group')
const inviteeName = computed(() => b.value?.invitee_name || __('The invitee'))
// Round robin only: which assignment rule, or the event type's own method, picked the host (assignment rules 44-ux §6).
const assignedBy = computed(() => assignedByText(b.value?.assigned_by))

// Each answer under the question's label exactly as the host wrote it (answer_rows); an answer to a removed
// question shows its key as a sentence ("company_size" -> "Company size").
const keyText = (k: string) => {
  const t = k.replace(/_/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}
const valueText = (v: unknown) => (Array.isArray(v) ? v.join(', ') : String(v ?? ''))
const answers = computed(() => {
  const rows = b.value?.answer_rows
  if (Array.isArray(rows)) return rows.map((r: any) => [r.label || keyText(String(r.key || '')), valueText(r.value)] as [string, string])
  const a = b.value?.answers
  if (!a || typeof a !== 'object') return [] as [string, string][]
  return Object.entries(a).map(([k, v]) => [keyText(k), valueText(v)] as [string, string])
})

// History rows in words.
const HISTORY: Record<string, string> = {
  created: __('Created'),
  accepted: __('Accepted'),
  declined: __('Declined'),
  expired: __('Expired'),
  rescheduled: __('Rescheduled'),
  cancelled: __('Cancelled'),
  no_show_marked: __('Marked as a no-show'),
  no_show_cleared: __('No-show mark removed'),
}
const historyText = (action: string) => HISTORY[action] || keyText(action || '')

// Integration rows: one clean name per job ("Email to the invitee", "Email to the host", "Google Calendar",
// "Webhook") and the status word as the Activity log prints it. An email is named by who it is for, from the
// `audience` host.get_booking adds to mail rows (48-ceo-review M5; 41-api-changes.md T-50); the same words as the
// Activity log (JobLogTable).
function integrationName(i: { kind?: string; provider?: string; audience?: string }): string {
  const p = String(i.provider || '').trim()
  switch (i.kind) {
    case 'mail':
      return i.audience === 'host' ? __('Email to the host') : i.audience === 'invitee' ? __('Email to the invitee') : __('Email')
    case 'calendar':
      return p ? __('{0} Calendar', [p]) : __('Calendar')
    case 'meeting':
      return p === 'Google' ? __('Google Meet') : p ? __('{0} meeting', [p]) : __('Video meeting')
    case 'webhook':
      return __('Webhook')
    default:
      return keyText(String(i.kind || p || ''))
  }
}
/** A reason as a sentence: the first letter upper case (the server's words are kept). */
const sentence = (t: unknown) => {
  const v = String(t || '').trim()
  return v.charAt(0).toUpperCase() + v.slice(1)
}
const integrationTone = (s: string) => (/fail|dead|error/i.test(s) ? 'danger' : /sent|done|ok|success/i.test(s) ? 'success' : 'neutral')

async function load() {
  loading.value = true
  error.value = null
  try {
    data.value = await api.get('host.get_booking', { uid: uid.value })
  } catch (e) {
    error.value = e
    data.value = null
  } finally {
    loading.value = false
  }
}
watch(
  uid,
  () => {
    if (!uid.value) return
    data.value = null
    result.value = ''
    load()
  },
  { immediate: true },
)

// Closing: the sheet closes first (so Reka runs its close focus step while the list is still on screen), then the
// route goes back to /bookings. Focus goes to the visible Open control of this booking's row, else the selected tab.
function setOpen(v: boolean) {
  if (v) return
  open.value = false
}
function onCloseFocus(e: Event) {
  // When the row has left the list (a cancelled booking on the Upcoming tab), focus goes to the selected tab instead.
  const visible = (el: HTMLElement) => el.getClientRects().length > 0
  const target =
    [...document.querySelectorAll<HTMLElement>(`[data-open-uid="${CSS.escape(uid.value)}"]`)].find(visible) ||
    [...document.querySelectorAll<HTMLElement>('main [role="tab"][aria-selected="true"]')].find(visible)
  if (target) {
    e.preventDefault()
    target.focus()
  }
  router.push({ path: '/bookings', query: route.query })
}

function openDialog(d: 'cancel' | 'decline' | 'reschedule') {
  message.value = ''
  actionError.value = ''
  dialog.value = d
}
// After a write the control that was used may be gone (Accept on a request that is now Confirmed), so focus moves to
// the result line, which also reads it out.
function showResult(text: string) {
  result.value = text
  nextTick(() => window.setTimeout(() => resultEl.value?.focus(), 0))
}

async function run(method: string, args: Record<string, any>, done: string) {
  busy.value = true
  actionError.value = ''
  result.value = ''
  try {
    await api.post(method, { uid: uid.value, ...args })
    dialog.value = ''
    emit('changed')
    await load()
    showResult(done)
  } catch (e: any) {
    actionError.value = errorCode(e) === 'SLOT_TAKEN' ? __('That time was just taken. Pick another.') : errorMessage(e)
  } finally {
    busy.value = false
  }
}
const accept = () => run('host.accept_booking', {}, __('Booking accepted'))
const decline = () => run('host.decline_booking', { reason: message.value.trim() }, __('Booking declined'))
const cancel = () => run('host.cancel_booking', { reason: message.value.trim() }, __('Booking cancelled'))
const reschedule = (start: string) => run('host.reschedule_booking', { start }, __('Booking rescheduled'))
async function setNoShow(on: boolean) {
  if (busy.value) return
  busy.value = true
  noShowError.value = ''
  try {
    await api.post('reports.set_no_show', { uid: uid.value, no_show: on })
    emit('changed')
    await load()
  } catch (e) {
    noShowError.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UiDrawer
    :open="open"
    side="end"
    size="md"
    :title="b ? b.event_title : __('Booking')"
    close-testid="drawer-close"
    data-testid="booking-drawer"
    @update:open="setOpen"
    @close-auto-focus="onCloseFocus"
  >
    <p ref="resultEl" role="status" tabindex="-1" class="text-sm font-medium text-ink outline-none" :class="result ? 'mb-4' : ''" data-testid="drawer-result">{{ result }}</p>

    <div v-if="missing" class="py-2" data-testid="drawer-missing">
      <h3 class="text-md font-semibold text-ink">{{ __('Booking not found') }}</h3>
      <p class="mt-1 text-sm text-ink-2">{{ __('It may have been removed.') }}</p>
      <UiButton class="mt-4" to="/bookings" :label="__('Back to bookings')" />
    </div>

    <UiDataState v-else :state="state" :label="__('This booking')" :error="error" :rows="4" :heading-level="3" @retry="load">
      <template #forbidden>
        <div class="py-2" data-testid="drawer-forbidden">
          <h3 class="text-md font-semibold text-ink">{{ __('You cannot open this booking') }}</h3>
          <p class="mt-1 text-sm text-ink-2">{{ __('This booking belongs to someone else.') }}</p>
          <UiButton class="mt-4" to="/bookings" :label="__('Back to bookings')" />
        </div>
      </template>

      <div v-if="b" class="divide-y divide-line" data-testid="drawer-body">
        <section class="pb-4">
          <span class="inline-flex flex-wrap gap-1">
            <UiBadge :tone="statusTone(b.status)" data-testid="drawer-status">{{ __(b.status) }}</UiBadge>
            <UiBadge v-if="b.no_show" tone="warning" icon="lucide-user-x" data-testid="drawer-no-show-badge">{{ __('No-show') }}</UiBadge>
          </span>
          <p class="mt-3 font-medium text-ink">{{ dayLong(b.start) }}</p>
          <p class="text-sm tabular-nums text-ink-2" data-testid="drawer-time">{{ timeRange(b.start, b.end) }} {{ zoneAbbr(b.start) }}</p>
          <p class="text-sm text-ink-2">{{ __('Times in {0}', [hostZone()]) }}</p>
        </section>

        <section class="py-4">
          <h3 class="text-sm font-medium text-ink-2">{{ __('Invitee') }}</h3>
          <p class="mt-1 font-medium text-ink">{{ b.invitee_name }}</p>
          <p v-if="b.invitee_email" class="break-all text-sm">
            <UiLink :href="'mailto:' + b.invitee_email" tone="muted">{{ b.invitee_email }}</UiLink>
          </p>
          <h3 class="mt-4 text-sm font-medium text-ink-2">{{ __('Host') }}</h3>
          <p class="mt-1 text-sm text-ink">{{ (b.hosts || []).join(', ') }}</p>
          <template v-if="assignedBy">
            <h3 class="mt-4 text-sm font-medium text-ink-2">{{ __('Assigned by') }}</h3>
            <p class="mt-1 text-sm text-ink" data-testid="drawer-assigned-by">{{ assignedBy }}</p>
          </template>
          <h3 class="mt-4 text-sm font-medium text-ink-2">{{ __('Where') }}</h3>
          <p class="mt-1 break-words text-sm text-ink">{{ b.location?.text || b.location?.type || b.location_type }}</p>
          <p v-if="b.join_url" class="mt-1 text-sm">
            <UiLink :href="b.join_url" external standalone>{{ __('Open video link') }}</UiLink>
          </p>
        </section>

        <section v-if="canMarkNoShow || b.no_show" class="py-4" data-testid="drawer-no-show">
          <h3 class="mb-2 text-sm font-medium text-ink-2">{{ __('Attendance') }}</h3>
          <UiSwitch
            :model-value="!!b.no_show"
            :disabled="busy || !canMarkNoShow || offline"
            :label="__('Invitee did not show up')"
            :help="b.no_show && b.no_show_at ? __('Marked on {0}', [dateTime(b.no_show_at)]) : __('Counts in your no-show rate on the Reports page.')"
            data-testid="no-show-switch"
            @update:model-value="setNoShow"
          />
          <p v-if="noShowError" role="alert" class="mt-2 text-sm text-danger">{{ noShowError }}</p>
        </section>

        <section v-if="answers.length" class="py-4" data-testid="drawer-answers">
          <h3 class="mb-2 text-sm font-medium text-ink-2">{{ __('Answers') }}</h3>
          <dl class="space-y-3 text-sm">
            <div v-for="([k, v], n) in answers" :key="n">
              <dt class="font-medium text-ink" data-testid="answer-label">{{ k }}</dt>
              <dd class="whitespace-pre-wrap break-words text-ink-2">{{ v }}</dd>
            </div>
          </dl>
        </section>

        <section class="py-4" data-testid="drawer-integrations">
          <h3 class="mb-2 text-sm font-medium text-ink-2">{{ __('Integrations') }}</h3>
          <p v-if="!(data.integrations || []).length" class="text-sm text-ink-2">{{ __('Nothing was sent to other services for this booking.') }}</p>
          <ul v-else class="divide-y divide-line">
            <li v-for="(i, n) in data.integrations" :key="n" class="py-2 text-sm">
              <div class="flex items-center justify-between gap-2">
                <span class="font-medium text-ink" data-testid="integration-name">{{ integrationName(i) }}</span>
                <UiBadge :tone="integrationTone(String(i.status || ''))" data-testid="integration-status">{{ __(String(i.status || '')) }}</UiBadge>
              </div>
              <p v-if="i.reason" class="mt-0.5 text-sm text-ink-2" data-testid="integration-reason">{{ sentence(i.reason) }}</p>
            </li>
          </ul>
        </section>

        <section class="pt-4" data-testid="drawer-history">
          <h3 class="mb-2 text-sm font-medium text-ink-2">{{ __('History') }}</h3>
          <ol class="space-y-2 border-s border-line ps-4">
            <li v-for="(h, n) in data.history || []" :key="n" class="text-sm">
              <span class="font-medium text-ink" data-testid="history-action">{{ historyText(String(h.action || '')) }}</span>
              <span v-if="h.by" class="text-ink-2">{{ ', ' + h.by }}</span>
              <div class="tabular-nums text-ink-2">{{ dateTime(h.at) }}</div>
            </li>
          </ol>
        </section>
      </div>
    </UiDataState>

    <template v-if="b && (canRespond || canChange)" #footer>
      <div class="flex w-full flex-col gap-2" data-testid="drawer-actions">
        <p v-if="offline" class="text-sm text-ink-2">
          {{ __('You are offline. Accept, decline, reschedule and cancel work again when you are back online.') }}
        </p>
        <p v-if="actionError && !dialog" role="alert" class="text-sm text-danger">{{ actionError }}</p>
        <div class="flex flex-wrap items-center gap-2">
          <template v-if="canRespond">
            <UiButton variant="primary" :label="__('Accept')" :loading="busy && !dialog" :disabled="offline || (busy && !!dialog)" data-testid="accept" @click="accept" />
            <UiButton variant="danger" :label="__('Decline')" :disabled="busy || offline" data-testid="decline" @click="openDialog('decline')" />
          </template>
          <UiButton v-if="canReschedule" :label="__('Reschedule')" :disabled="busy || offline" data-testid="reschedule" @click="openDialog('reschedule')" />
          <UiButton v-if="canChange && !canRespond" variant="danger" :label="__('Cancel booking')" :disabled="busy || offline" data-testid="cancel" @click="openDialog('cancel')" />
          <UiButton v-else-if="canChange" variant="quiet" :label="__('Cancel booking')" :disabled="busy || offline" data-testid="cancel" @click="openDialog('cancel')" />
        </div>
      </div>
    </template>
  </UiDrawer>

  <UiAlertDialog
    :open="dialog === 'cancel' || dialog === 'decline'"
    :title="dialog === 'decline' ? __('Decline this request?') : __('Cancel this booking?')"
    :description="
      dialog === 'decline'
        ? __('{0} gets an email that the request is declined, and the time is free again.', [inviteeName])
        : __('{0} gets an email that the booking is cancelled, and the time is free for others.', [inviteeName])
    "
    :confirm-label="dialog === 'decline' ? __('Decline request') : __('Cancel booking')"
    :cancel-label="dialog === 'decline' ? __('Keep request') : __('Keep booking')"
    :loading="busy"
    :confirm-disabled="offline"
    confirm-testid="confirm-yes"
    cancel-testid="confirm-keep"
    :data-testid="'confirm-' + dialog"
    @update:open="(v: boolean) => !v && (dialog = '')"
    @confirm="dialog === 'decline' ? decline() : cancel()"
  >
    <UiTextarea
      id="bk-msg"
      v-model="message"
      :label="__('Message to the invitee')"
      optional
      :rows="3"
      maxlength="500"
      data-testid="confirm-message"
    />
    <p v-if="actionError" role="alert" class="mt-3 text-sm text-danger">{{ actionError }}</p>
  </UiAlertDialog>

  <ReschedulePicker
    :open="dialog === 'reschedule'"
    :uid="uid"
    :current-start="b?.start"
    :current-end="b?.end"
    :busy="busy"
    :error="dialog === 'reschedule' ? actionError : ''"
    @update:open="(v: boolean) => !v && (dialog = '')"
    @pick="reschedule"
  />
</template>
