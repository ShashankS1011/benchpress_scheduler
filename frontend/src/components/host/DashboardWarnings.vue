<script setup lang="ts">
// Dashboard notices (R-05, R-06, R-14; 44-ux-spec.md sections 2.8 and 3.5), most urgent first, from host.get_dashboard
// `warnings` and `alerts`, plus the host's `waiting_on` keys from host.get_setup_state (stores/setup.ts).
// A host who waits on a workspace step gets "Waiting for your admin" and two lines: what is waiting, then what it means
// and what works now (47-finish-review host 6: the step is named once, not three times). Always worded "a Scheduler
// admin in your workspace", never a name (plan 40 D-30). Those replace the
// host's email and failed-mail notices (testids email-banner and mail-failed-banner stay on the outer element).
// An admin: the email notice is left out while the "Set up the workspace" block shows the email step (`setupEmail`);
// otherwise Benchpress staff (System Manager, Administrator) get "Set up email" (Settings > Email; owner, 12 Dec 2026:
// no Desk link anywhere), and a Scheduler Admin is told to write to their Benchpress contact. Admins also see background jobs off,
// paused or not running (workers down; "whoever runs the server"": a server operator, not a workspace admin), other hosts' calendars, all failed
// booking emails. A demo site captures mail on purpose, so there the demo note replaces the email notice.
// Each notice: an icon, a bold first line, one or two lines, at most one action; the meaning is in the words.
// Every notice can be dismissed (owner, 12 Dec 2026: a clean dashboard). A dismissed notice stays hidden for this person
// in this browser until what it says changes (a new failed email, another calendar to reconnect), then it shows again.
import { computed, ref } from 'vue'
import { UiButton } from '@/components/ui'
import { __, plural } from '@/i18n'
import { session } from '@/stores/session'
import { settingsTo } from '@/lib/settingsLink'
import type { WaitingOn } from '@/stores/setup'

export interface DashboardAlerts {
  calendar_provider?: string
  calendars_to_reconnect?: { display_name: string; provider: string }[]
  mail_failed?: number
}

const props = defineProps<{
  warnings: string[]
  alerts?: DashboardAlerts
  admin: boolean
  demo: boolean
  staff?: boolean
  /** The host's waiting_on keys; pass them only when `workspace` is null (a host). */
  waiting?: WaitingOn[]
  /** The admin's setup block is showing the email step as not done, so the email notice is left out. */
  setupEmail?: boolean
}>()

/** Settings > Email: the outgoing email account is set up in the app. */
const emailSettings = computed(() => settingsTo('email'))

// Dismissed notices: key -> what the notice said when it was dismissed (localStorage, per person, this browser).
const DISMISS_KEY = 'bp.dismissed.' + (session.user || 'Guest')
function readDismissed(): Record<string, string> {
  try {
    const v = JSON.parse(window.localStorage.getItem(DISMISS_KEY) || '{}')
    return v && typeof v === 'object' ? v : {}
  } catch {
    return {}
  }
}
const dismissed = ref<Record<string, string>>(readDismissed())
const shown = (key: string, said: string) => dismissed.value[key] !== said
function dismiss(key: string, said: string) {
  dismissed.value = { ...dismissed.value, [key]: said }
  try {
    window.localStorage.setItem(DISMISS_KEY, JSON.stringify(dismissed.value))
  } catch {
    // Blocked storage: the notice is hidden until the page reloads.
  }
}
const has = (key: string) => props.warnings.includes(key)
const waits = (key: string) => !props.admin && (props.waiting || []).some((w) => w.key === key)
const email = computed(() => (has('email_not_set_up') || waits('email')) && !props.demo && !(props.admin && props.setupEmail) && shown('email', '1'))
const schedulerOff = computed(() => props.admin && has('scheduler_off') && shown('scheduler', 'off'))
const schedulerPaused = computed(() => props.admin && !has('scheduler_off') && has('scheduler_paused') && shown('scheduler', 'paused'))
const jobsStalled = computed(() => props.admin && !has('scheduler_off') && !has('scheduler_paused') && has('jobs_stalled') && shown('scheduler', 'stalled'))
const myCalendarRaw = computed(() => (has('calendar_needs_reconnect') ? props.alerts?.calendar_provider || __('calendar') : ''))
const myCalendar = computed(() => (myCalendarRaw.value && shown('my-calendar', myCalendarRaw.value) ? myCalendarRaw.value : ''))
const othersRaw = computed(() => (props.admin && has('calendars_need_reconnect') ? props.alerts?.calendars_to_reconnect || [] : []))
const othersSaid = computed(() => othersRaw.value.map((c) => `${c.display_name} (${c.provider})`).join(', '))
const others = computed(() => (othersRaw.value.length && shown('calendars', othersSaid.value) ? othersRaw.value : []))
const failedCount = computed(() => (has('mail_failed') ? Number(props.alerts?.mail_failed || 0) : 0))
const failed = computed(() => (failedCount.value && shown('mail-failed', String(failedCount.value)) ? failedCount.value : 0))
const othersText = computed(() => others.value.map((c) => `${c.display_name} (${c.provider})`).join(', '))
const calendarKeys = computed(() => waits('calendar_keys') && shown('calendar-keys', '1'))
const demoNote = computed(() => !!props.demo && shown('demo', '1'))
const any = computed(
  () =>
    email.value ||
    schedulerOff.value ||
    schedulerPaused.value ||
    jobsStalled.value ||
    !!myCalendar.value ||
    others.value.length > 0 ||
    failed.value > 0 ||
    calendarKeys.value ||
    demoNote.value,
)

const failedLine = computed(() =>
  plural(
    failed.value,
    'In the last 7 days, {0} booking email to your invitees was not delivered.',
    'In the last 7 days, {0} booking emails to your invitees were not delivered.',
  ),
)
</script>

<template>
  <div v-if="any" class="grid gap-3" data-testid="dashboard-warnings">
    <!-- Host: waiting on a workspace step (section 3.5). -->
    <div v-if="email && !admin" role="status" data-testid="email-banner">
      <div class="flex items-start gap-3 rounded-surface bg-sunk p-4 text-sm text-ink" data-testid="waiting-admin-email">
        <span class="lucide-hourglass mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
        <div class="min-w-0 flex-1">
          <p class="font-semibold">{{ __('Waiting for your admin') }}</p>
          <p>{{ __('Waiting for a Scheduler admin in your workspace to set up email.') }}</p>
          <p class="mt-1 text-ink-2">{{ __('Until then, booking confirmations and reminders are not sent. People can still book you, and the emails go out once email works.') }}</p>
        </div>
        <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-email" @click="dismiss('email', '1')" />
      </div>
    </div>

    <div v-if="calendarKeys" role="status" class="flex items-start gap-3 rounded-surface bg-sunk p-4 text-sm text-ink" data-testid="waiting-admin-calendar_keys">
      <span class="lucide-hourglass mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
      <div class="min-w-0 flex-1">
        <p class="font-semibold">{{ __('Waiting for your admin') }}</p>
        <p>{{ __('Waiting for a Scheduler admin in your workspace to add the Google or Zoho keys.') }}</p>
        <p class="mt-1 text-ink-2">{{ __('Until then you cannot connect your calendar. Jitsi video links work now.') }}</p>
      </div>
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-calendar-keys" @click="dismiss('calendar-keys', '1')" />
    </div>

    <div v-if="failed && !admin" role="status" data-testid="mail-failed-banner">
      <div class="flex items-start gap-3 rounded-surface bg-sunk p-4 text-sm text-ink" data-testid="waiting-admin-mail_failed">
        <span class="lucide-hourglass mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
        <div class="min-w-0 flex-1">
          <p class="font-semibold">{{ __('Waiting for your admin') }}</p>
          <p>{{ __('Waiting for a Scheduler admin in your workspace to check the email account.') }}</p>
          <p class="mt-1 text-ink-2">{{ failedLine }}</p>
        </div>
        <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-mail-failed" @click="dismiss('mail-failed', String(failedCount))" />
      </div>
    </div>

    <!-- Admin: email not set up, when the setup block does not already say so. -->
    <div
      v-if="email && admin"
      role="alert"
      class="flex flex-wrap items-start gap-3 rounded-surface bg-danger-soft p-4 text-sm text-ink"
      data-testid="email-banner"
    >
      <span class="lucide-mail-warning mt-0.5 size-4 shrink-0 text-danger" aria-hidden="true"></span>
      <div class="min-w-0 flex-[1_1_16rem]">
        <p class="font-semibold">{{ __('Email is not set up') }}</p>
        <p>
          {{ __('Confirmations and reminders cannot be sent until an outgoing email account is added.') }}
          <template v-if="staff">{{ ' ' }}{{ __('Set it up in Settings, Email; the waiting emails go out once it works.') }}</template>
          <template v-else>{{ ' ' }}{{ __('Write to your Benchpress contact; the waiting emails go out once it works.') }}</template>
        </p>
      </div>
      <UiButton v-if="staff" :to="emailSettings" size="sm" :label="__('Set up email')" data-testid="email-banner-open" />
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-email" @click="dismiss('email', '1')" />
    </div>

    <div
      v-if="myCalendar"
      role="status"
      class="flex flex-wrap items-start gap-3 rounded-surface bg-warn-soft p-4 text-sm text-ink"
      data-testid="calendar-banner"
    >
      <span class="lucide-calendar-x mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true"></span>
      <div class="min-w-0 flex-[1_1_16rem]">
        <p class="font-semibold">{{ __('Connect your {0} account again', [myCalendar]) }}</p>
        <p>{{ __('New bookings are not added to your calendar, and your busy times there are not checked, so people can book times when you are busy.') }}</p>
      </div>
      <UiButton to="/integrations" size="sm" :label="__('Open Integrations')" data-testid="calendar-banner-open" />
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-my-calendar" @click="dismiss('my-calendar', myCalendar)" />
    </div>

    <div
      v-if="failed && admin"
      role="status"
      class="flex flex-wrap items-start gap-3 rounded-surface bg-warn-soft p-4 text-sm text-ink"
      data-testid="mail-failed-banner"
    >
      <span class="lucide-mail-x mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true"></span>
      <div class="min-w-0 flex-[1_1_16rem]">
        <p class="font-semibold">{{ plural(failed, '{0} booking email was not delivered', '{0} booking emails were not delivered') }}</p>
        <p>{{ __('In the last 7 days. The Activity log shows why; once the email account works, retry them there.') }}</p>
      </div>
      <UiButton
        :to="{ path: '/integrations/log', query: { status: 'Failed' } }"
        size="sm"
        :label="__('Open Activity log')"
        data-testid="mail-failed-open"
      />
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-mail-failed" @click="dismiss('mail-failed', String(failedCount))" />
    </div>

    <div
      v-if="others.length"
      role="status"
      class="flex items-start gap-3 rounded-surface bg-warn-soft p-4 text-sm text-ink"
      data-testid="calendars-banner"
    >
      <span class="lucide-calendar-x mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true"></span>
      <div class="min-w-0 flex-1">
        <p class="font-semibold">{{ plural(others.length, '{0} host must connect their calendar again', '{0} hosts must connect their calendar again') }}</p>
        <p>{{ othersText }}</p>
        <p class="mt-1">{{ __('Their new bookings are not added to their calendar and their busy times are not checked. Each of them got an email.') }}</p>
      </div>
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-calendars" @click="dismiss('calendars', othersSaid)" />
    </div>

    <div
      v-if="schedulerOff || schedulerPaused || jobsStalled"
      role="status"
      class="flex items-start gap-3 rounded-surface bg-warn-soft p-4 text-sm text-ink"
      data-testid="scheduler-banner"
    >
      <span class="lucide-clock-alert mt-0.5 size-4 shrink-0 text-warn" aria-hidden="true"></span>
      <div v-if="schedulerOff" class="min-w-0 flex-1">
        <p class="font-semibold">{{ __('Background jobs are off') }}</p>
        <p>{{ __('Reminders are not sent, unanswered requests do not expire and meetings are not marked done. Ask whoever runs the server to turn on the scheduler.') }}</p>
      </div>
      <div v-else-if="jobsStalled" class="min-w-0 flex-1">
        <p class="font-semibold">{{ __('Background jobs are not running') }}</p>
        <p>{{ __('Reminders are not sent, unanswered requests do not expire and meetings are not marked done until they run again. Ask whoever runs the server to check the background workers.') }}</p>
      </div>
      <div v-else class="min-w-0 flex-1">
        <p class="font-semibold">{{ __('Background jobs are paused') }}</p>
        <p>{{ __('Reminders are not sent, unanswered requests do not expire and meetings are not marked done until they start again. Ask whoever runs the server to start them again.') }}</p>
      </div>
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-scheduler" @click="dismiss('scheduler', schedulerOff ? 'off' : jobsStalled ? 'stalled' : 'paused')" />
    </div>

    <div v-if="demoNote" role="status" class="flex items-center gap-3 rounded-surface bg-sunk px-4 py-2.5 text-sm text-ink" data-testid="demo-note">
      <span class="lucide-info size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
      <span class="min-w-0 flex-1">{{ __('Demo mode: emails are captured, not sent.') }}</span>
      <UiButton variant="quiet" size="sm" icon="lucide-x" class="-me-2 -mt-1 shrink-0 text-ink-2" :aria-label="__('Dismiss')" data-testid="dismiss-demo" @click="dismiss('demo', '1')" />
    </div>
  </div>
</template>
