<script setup lang="ts">
// Dashboard (plan 40 S-02; 44-ux-spec.md sections 2.2 to 2.8 and 3). Two GET calls per visit: host.get_dashboard and
// host.get_setup_state (stores/setup.ts, fresh on each visit). Top to bottom: the admin's "Set up the workspace" (or a
// host's "Waiting for your admin" notices, inside DashboardWarnings), the other notices, one row of figures, then the
// main object, the next bookings as a timeline, beside a side column with "Get ready" and "Your links".
// The six states go through UiDataState: loading (nothing for a second, then a skeleton in this layout), error with
// Try again, forbidden (403), offline (never loaded while offline), ready; the timeline has its own empty state.
// Accept and Decline act on requests and reload; Decline asks first (UiAlertDialog, ux spec section 9 row 3).
// Copy link puts the full URL (origin + the server's path) on the clipboard and says so on the button for 4 s.
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiButton, UiDataState, UiLink, failureState } from '@/components/ui'
import type { UiDataStatus } from '@/components/ui'
import OnboardingChecklist from '@/components/host/OnboardingChecklist.vue'
import BookingMiniList, { type BookingRow } from '@/components/host/BookingMiniList.vue'
import DashboardWarnings, { type DashboardAlerts } from '@/components/host/DashboardWarnings.vue'
import { __, plural } from '@/i18n'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { toast } from '@/lib/toast'
import { fmt, localDay, zoneLabel } from '@/lib/when'
import { isSystemManager, session } from '@/stores/session'
import { connection } from '@/stores/ui'
import { loadSetup, setup } from '@/stores/setup'

// Loaded only when needed, to keep the dashboard closure inside its budget (plan 40 T-14, 115 kB gzip): the setup
// block (admins only), the decline dialog (opened on a request) and the copy fallback field (a blocked clipboard).
const WorkspaceSetup = defineAsyncComponent(() => import('@/components/host/WorkspaceSetup.vue'))
// Loaded after the page: its menu and dialog stay out of the dashboard's first load (check:bundle budget).
const WatchVideo = defineAsyncComponent(() => import('@/components/common/WatchVideo.vue'))
const UiAlertDialog = defineAsyncComponent(() => import('@/components/ui/UiAlertDialog.vue'))
const UiTextarea = defineAsyncComponent(() => import('@/components/ui/UiTextarea.vue'))
const UiInput = defineAsyncComponent(() => import('@/components/ui/UiInput.vue'))

interface EventTypeLite {
  name: string
  title: string
  color: string
  url: string
}
interface DashboardData {
  checklist: { key: string; done: boolean }[]
  today: BookingRow[]
  upcoming: BookingRow[]
  pending: BookingRow[]
  counts: { d7: number; d30: number }
  event_types: EventTypeLite[]
  warnings: string[]
  alerts?: DashboardAlerts
}

const LINKS_SHOWN = 6

// The figures count meetings held (the Reports "Meetings held" rule). The 7 day figure opens Reports on the same days:
// today and the six days before it, in the host's zone.
const last7 = (() => {
  const to = localDay(new Date().toISOString())
  const from = new Date(to + 'T12:00:00Z')
  from.setUTCDate(from.getUTCDate() - 6)
  return { period: 'custom', from: from.toISOString().slice(0, 10), to }
})()

const dash = createResource<DashboardData>({ url: 'host.get_dashboard', method: 'GET', auto: true })
const data = computed(() => dash.data)
onMounted(() => loadSetup({ fresh: true }))

// --- states ----------------------------------------------------------------------------------------------------
// A failed load maps through the kit's failureState (31 section 2.5.6): 403 is forbidden; no answer, 502, 503, 504 or
// the offline flag is offline; anything else is an error. Ready waits for the setup state too, so stateOf alone does
// not fit here.
const state = computed<UiDataStatus>(() => {
  if (data.value && (setup.loaded || setup.error || !setup.loading)) return 'ready'
  if (dash.error && !data.value) return failureState(dash.error)
  return 'loading'
})
// Loading shows nothing for the first second, then the skeleton (44-ux-spec.md section 0).
const slow = ref(false)
const slowTimer = window.setTimeout(() => (slow.value = true), 1000)
onUnmounted(() => window.clearTimeout(slowTimer))
const errorDetail = computed(() => {
  const e = dash.error as { code?: string | null } | null
  return e?.code ? errorMessage(e) : ''
})
function retry() {
  dash.reload()
  loadSetup({ fresh: true })
}
// Settings opens as a dialog over this page (`?settings=<key>`). A step done there (Branding saved, a host invited)
// must show when it closes, so the dashboard and the setup state load again then (qa close-out, admin-first story).
const route = useRoute()
watch(
  () => route.query.settings,
  (now, before) => {
    if (before && !now) retry()
  },
)

// --- who sees what ------------------------------------------------------------------------------------------------
const workspace = computed(() => setup.workspace)
/** The admin's setup block shows the email step as not done, so the email notice is not repeated. */
const setupEmail = computed(() => !!workspace.value && !workspace.value.ready && workspace.value.steps.some((s) => s.key === 'email' && !s.done))
/** waiting_on is shown to hosts only (workspace is null for a host). */
const waiting = computed(() => (workspace.value ? [] : setup.waitingOn))
const noHostAdmin = computed(() => !session.host && !!session.isAdmin)
// Notices quiet the checklist's "all set" note. A demo site captures mail on purpose, so the demo note replaces the
// email alarm.
const hasBanner = computed(() => {
  const w = (data.value?.warnings || []).filter(
    (k) => !(k === 'email_not_set_up' && session.demoMode) && !((k === 'scheduler_off' || k === 'scheduler_paused') && !session.isAdmin),
  )
  return w.length > 0 || session.demoMode
})

// --- the timeline -------------------------------------------------------------------------------------------------
const nowIso = new Date().toISOString()
const todayKey = localDay(nowIso)
const tomorrowKey = (() => {
  const d = new Date(todayKey + 'T12:00:00Z')
  d.setUTCDate(d.getUTCDate() + 1)
  return d.toISOString().slice(0, 10)
})()
const longDay = (iso: string) => fmt(iso, { weekday: 'long', day: 'numeric', month: 'long' })
const today = longDay(nowIso)

interface Day {
  key: string
  label: string
  rows: BookingRow[]
}
const days = computed<Day[]>(() => {
  const d = data.value
  if (!d) return []
  const pending = new Set(d.pending.map((r) => r.uid))
  const seen = new Set<string>()
  const byDay = new Map<string, BookingRow[]>([[todayKey, []]])
  for (const r of [...d.today, ...d.upcoming]) {
    if (seen.has(r.uid) || pending.has(r.uid)) continue
    seen.add(r.uid)
    const key = localDay(r.start)
    if (!byDay.has(key)) byDay.set(key, [])
    byDay.get(key)!.push(r)
  }
  return [...byDay.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, rows]) => {
      rows.sort((a, b) => a.start.localeCompare(b.start))
      const name = key === todayKey ? today : longDay(rows[0]?.start || key + 'T12:00:00Z')
      const label = key === todayKey ? __('Today, {0}', [name]) : key === tomorrowKey ? __('Tomorrow, {0}', [name]) : name
      return { key, label, rows }
    })
})
// Today first (always there once the timeline has rows), then the later days in order.
const todayRow = computed(() => days.value.find((d) => d.key === todayKey))
const laterDays = computed(() => days.value.filter((d) => d.key !== todayKey))
const timelineState = computed<UiDataStatus>(() => {
  const d = data.value
  if (!d) return 'loading'
  return d.pending.length || d.today.length || d.upcoming.length ? 'ready' : 'empty'
})

// --- figures and links --------------------------------------------------------------------------------------------
// One column below 1024 px: the figures, then the work, then setup. A request to answer comes before "Get ready"
// (47-finish-review host 1); with nothing to answer a host's "Get ready" stays first, an admin's after the figures.
const answerFirst = computed(() => !!data.value?.pending.length)
const order = computed(() => {
  if (answerFirst.value) return { counts: 'order-1', ready: 'order-3', timeline: 'order-2' }
  return workspace.value ? { counts: 'order-1', ready: 'order-2', timeline: 'order-3' } : { counts: 'order-2', ready: 'order-1', timeline: 'order-3' }
})

const links = computed(() => (data.value?.event_types || []).slice(0, LINKS_SHOWN))
const moreLinks = computed(() => (data.value?.event_types || []).length > LINKS_SHOWN)

const fullUrl = (path: string) => (/^https?:\/\//.test(path) ? path : window.location.origin + path)
// A link path in pieces that each end in "/", so the line can break after a "/" (a <wbr> between pieces) from 768 px
// up, where DESIGN.md (Dashboard) rules a path is never cut; below 768 px the line is shortened with an ellipsis.
const pathParts = (path: string) => path.match(/[^/]*\/|[^/]+$/g) || [path]

// Copy: the result shows on the button for 4 s ("Link copied"); a blocked clipboard shows the address to select.
const copied = ref<string | null>(null)
const copyFailed = ref<string | null>(null)
let copiedTimer: number | undefined
onUnmounted(() => window.clearTimeout(copiedTimer))

async function writeClipboard(text: string): Promise<boolean> {
  try {
    if (!navigator.clipboard?.writeText) return false
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
async function copy(path: string, key: string) {
  const url = fullUrl(path)
  if (await writeClipboard(url)) {
    copyFailed.value = null
    copied.value = key
    window.clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => (copied.value = null), 4000)
  } else {
    copied.value = null
    copyFailed.value = url
  }
}
const copyFirst = (key: string) => {
  const first = data.value?.event_types?.[0]
  if (first) copy(first.url, key)
  else toast.info(__('Create an event type first.'))
}
function selectAll(e: FocusEvent) {
  ;(e.target as HTMLInputElement | null)?.select?.()
}

// --- Accept and Decline -------------------------------------------------------------------------------------------
const busy = ref<string | null>(null)
async function accept(r: BookingRow) {
  busy.value = r.uid
  try {
    await api.post('host.accept_booking', { uid: r.uid })
    toast.success(__('Booking accepted'))
    dash.reload()
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    busy.value = null
  }
}
const declining = ref<BookingRow | null>(null)
const reason = ref('')
const declineError = ref('')
const declineBusy = ref(false)
function askDecline(r: BookingRow) {
  declining.value = r
  reason.value = ''
  declineError.value = ''
}
async function confirmDecline() {
  const r = declining.value
  if (!r) return
  declineBusy.value = true
  declineError.value = ''
  try {
    await api.post('host.decline_booking', { uid: r.uid, reason: reason.value.trim() })
    toast.success(__('Booking declined'))
    declining.value = null
    reason.value = ''
    dash.reload()
  } catch (e) {
    declineError.value = errorMessage(e)
  } finally {
    declineBusy.value = false
  }
}
</script>

<template>
  <PageHeader :title="__('Dashboard')" :subtitle="today">
    <template #actions>
      <WatchVideo :videos="['dashboard', 'how-it-works']" />
    </template>
  </PageHeader>

  <UiDataState :state="state">
    <template #loading>
      <div aria-busy="true" data-testid="dashboard-loading">
        <span class="sr-only">{{ __('Loading {0}', [__('Dashboard')]) }}</span>
        <div v-if="slow" class="grid gap-6 lg:grid-cols-3 lg:gap-x-8" aria-hidden="true">
          <div class="flex gap-8 lg:col-span-3">
            <div v-for="i in 2" :key="i" class="h-14 w-28 rounded-control bg-sunk"></div>
          </div>
          <div class="rounded-surface border border-line bg-paper-2 p-5 lg:col-span-2">
            <div class="mb-5 h-5 w-40 rounded-control bg-sunk"></div>
            <div v-for="g in 3" :key="g" class="mb-5">
              <div class="mb-3 h-4 w-48 rounded-control bg-sunk"></div>
              <div v-for="r in 2" :key="r" class="mb-3 flex gap-3">
                <div class="h-10 w-16 rounded-control bg-sunk"></div>
                <div class="h-10 flex-1 rounded-control bg-sunk"></div>
              </div>
            </div>
          </div>
          <div class="flex flex-col gap-6">
            <div class="h-40 rounded-surface border border-line bg-paper-2"></div>
            <div class="h-32 rounded-surface border border-line bg-paper-2"></div>
          </div>
        </div>
      </div>
    </template>

    <template #error>
      <div role="alert" class="max-w-[30rem]" data-testid="dashboard-error">
        <h2 class="text-md font-semibold text-ink">{{ __('{0} did not load', [__('Dashboard')]) }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
        <p v-if="errorDetail" class="mt-1 text-sm text-ink-2">{{ errorDetail }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="dashboard-retry" @click="retry" />
      </div>
    </template>

    <template #forbidden>
      <div class="max-w-[30rem]" data-testid="dashboard-forbidden">
        <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('You cannot see these bookings. Ask a Scheduler admin in your workspace for access.') }}</p>
      </div>
    </template>

    <template #offline>
      <div class="max-w-[30rem]" data-testid="dashboard-offline">
        <h2 class="text-md font-semibold text-ink">{{ __('You are offline') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('This page needs a connection to load. It loads when you are back online.') }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="dashboard-retry" @click="retry" />
      </div>
    </template>

    <div v-if="data" class="flex flex-col gap-6" data-testid="dashboard">
      <!-- One live region for every Copy on this page, beside the buttons and not round them: Reka's hideOthers keeps
           [aria-live] subtrees, so a live button stayed reachable behind an open dialog or drawer (T-38 apg-dialog). -->
      <span class="sr-only" aria-live="polite" data-testid="copy-live">{{ copied ? __('Link copied') : '' }}</span>
      <WorkspaceSetup v-if="workspace" :workspace="workspace" />
      <OnboardingChecklist v-if="noHostAdmin" :items="data.checklist" :no-host="true" :admin="true" />

      <DashboardWarnings
        :warnings="data.warnings || []"
        :alerts="data.alerts"
        :admin="!!session.isAdmin"
        :staff="isSystemManager()"
        :demo="!!session.demoMode"
        :waiting="waiting"
        :setup-email="setupEmail"
      />

      <div class="grid grid-cols-1 gap-6 lg:grid-cols-3 lg:items-start lg:gap-x-8">
        <!-- One row of figures (section 2.6): no card around each, left aligned. Each link's name is its visible
             words ("3 meetings held in 7 days"), so the name contains the label (WCAG 2.2 2.5.3). -->
        <div
          class="grid grid-cols-3 gap-x-4 gap-y-4 sm:flex sm:flex-wrap sm:gap-x-8 lg:order-none lg:col-span-3 lg:row-start-1"
          :class="order.counts"
          data-testid="counts"
        >
          <UiLink
            v-if="data.pending.length"
            to="/bookings?tab=pending"
            plain
            tone="ink"
            standalone
            class="flex-col !items-start hover:text-accent-text"
            data-testid="count-pending"
          >
            <p class="text-xl font-semibold tabular-nums" data-testid="count-pending-value">{{ data.pending.length }}</p>
            <p class="text-sm text-ink-2">{{ plural(data.pending.length, 'request to answer', 'requests to answer') }}</p>
          </UiLink>
          <UiLink
            :to="{ path: '/reports', query: last7 }"
            plain
            tone="ink"
            standalone
            class="flex-col !items-start hover:text-accent-text"
            data-testid="count-d7"
          >
            <p class="text-xl font-semibold tabular-nums" data-testid="count-d7-value">{{ data.counts.d7 }}</p>
            <p class="text-sm text-ink-2">
              <span data-testid="count-d7-label">{{ plural(data.counts.d7, 'meeting held', 'meetings held') }}</span>
              {{ __('in 7 days') }}
            </p>
          </UiLink>
          <UiLink
            :to="{ path: '/reports', query: { period: 'last_30' } }"
            plain
            tone="ink"
            standalone
            class="flex-col !items-start hover:text-accent-text"
            data-testid="count-d30"
          >
            <p class="text-xl font-semibold tabular-nums" data-testid="count-d30-value">{{ data.counts.d30 }}</p>
            <p class="text-sm text-ink-2">
              <span data-testid="count-d30-label">{{ plural(data.counts.d30, 'meeting held', 'meetings held') }}</span>
              {{ __('in 30 days') }}
            </p>
          </UiLink>
        </div>

        <!-- Next bookings: the main object (section 2.5). -->
        <section
          class="min-w-0 rounded-surface border border-line bg-paper-2 p-4 sm:p-5 lg:order-none lg:col-span-2 lg:col-start-1 lg:row-start-2"
          :class="order.timeline"
          aria-labelledby="timeline-title"
          data-testid="timeline"
        >
          <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h2 id="timeline-title" class="text-md font-semibold text-ink">{{ __('Next bookings') }}</h2>
            <UiLink to="/bookings" standalone class="text-sm" data-testid="all-bookings">{{ __('All bookings') }}</UiLink>
          </div>
          <p class="text-sm text-ink-2" data-testid="zone-note">{{ __('Times in {0}', [zoneLabel()]) }}</p>
          <p v-if="connection.offline" role="status" class="mt-3 rounded-control bg-sunk px-3 py-2 text-sm text-ink" data-testid="timeline-offline">
            {{ __('You are offline. These bookings may be out of date.') }}
          </p>

          <div class="mt-2" data-testid="upcoming">
            <UiDataState :state="timelineState">
              <template #empty>
                <div class="py-6" data-testid="timeline-empty">
                  <h3 class="text-sm font-semibold text-ink">{{ __('No upcoming bookings') }}</h3>
                  <p class="mt-1 text-sm text-ink-2">{{ __('When someone books one of your links, it shows here with its time.') }}</p>
                  <UiButton
                    v-if="data.event_types.length"
                    class="mt-4"
                    variant="secondary"
                    icon="lucide-copy"
                    :label="copied === 'empty' ? __('Link copied') : __('Copy a link')"
                    data-testid="timeline-empty-action"
                    @click="copyFirst('empty')"
                  />
                  <UiButton v-else class="mt-4" variant="secondary" to="/event-types" :label="__('Create an event type')" data-testid="timeline-empty-action" />
                </div>
              </template>

              <section v-if="data.pending.length" class="mt-4" aria-labelledby="pending-title" data-testid="pending">
                <h3 id="pending-title" class="mb-2 text-sm font-semibold text-ink">{{ __('To answer') }}</h3>
                <BookingMiniList :rows="data.pending" show-date pending :show-host="!!session.isAdmin" :busy-uid="busy" @accept="accept" @decline="askDecline" />
              </section>

              <!-- Today keeps its own section and the test id "today" it had at aed3158 (plan 8.2.4). -->
              <section v-if="todayRow" class="mt-4" :aria-labelledby="'day-' + todayRow.key" data-testid="today">
                <h3 :id="'day-' + todayRow.key" class="mb-2 text-sm font-semibold text-ink">{{ todayRow.label }}</h3>
                <div :data-testid="'timeline-day-' + todayRow.key">
                  <p v-if="!todayRow.rows.length" class="text-sm text-ink-2">{{ __('Nothing booked today.') }}</p>
                  <BookingMiniList v-else :rows="todayRow.rows" :show-host="!!session.isAdmin" />
                </div>
              </section>
              <section
                v-for="d in laterDays"
                :key="d.key"
                class="mt-4"
                :aria-labelledby="'day-' + d.key"
                :data-testid="'timeline-day-' + d.key"
              >
                <h3 :id="'day-' + d.key" class="mb-2 text-sm font-semibold text-ink">{{ d.label }}</h3>
                <BookingMiniList :rows="d.rows" :show-host="!!session.isAdmin" />
              </section>
            </UiDataState>
          </div>
        </section>

        <!-- Side column: Get ready (until done) and Your links. Below 1024 px its parts join the one column. -->
        <div class="contents lg:col-start-3 lg:row-start-2 lg:flex lg:flex-col lg:gap-6">
          <div
            v-if="!noHostAdmin"
            :class="order.ready"
            class="min-w-0 empty:hidden lg:order-none [&:has(>[data-testid=checklist-dismissed])]:hidden"
          >
            <OnboardingChecklist
              :items="data.checklist"
              :quiet="hasBanner"
              :no-host="!session.host"
              :admin="!!session.isAdmin"
              :copy-label="copied === 'checklist' ? __('Link copied') : ''"
              @copy-link="copyFirst('checklist')"
            />
          </div>

          <section
            class="order-4 min-w-0 rounded-surface border border-line bg-paper-2 p-4 sm:p-5 lg:order-none"
            aria-labelledby="links-title"
            data-testid="your-links"
          >
            <!-- UX-R: an admin's list holds every host's event types (host.get_dashboard), so it is not "Your links". -->
            <h2 id="links-title" class="text-md font-semibold text-ink">{{ session.isAdmin ? __('Links in this workspace') : __('Your links') }}</h2>
            <div class="mt-3" data-testid="event-types">
              <ul v-if="links.length" class="flex flex-col divide-y divide-line">
                <li v-for="et in links" :key="et.name" class="flex items-start gap-3 py-2.5 first:pt-0">
                  <div class="min-w-0 flex-1">
                    <p class="break-words text-sm font-medium text-ink">{{ et.title }}</p>
                    <!-- Below 768 px one line, cut with an ellipsis (48-ceo-review M17); from 768 px up the whole path,
                         wrapping after a "/" (DESIGN.md Dashboard, 53-design-review R1-04). Copy link carries the address. -->
                    <p
                      class="truncate text-sm text-ink-2 md:overflow-visible md:whitespace-normal md:text-clip md:break-words"
                      :title="et.url"
                      data-testid="link-path"
                    ><template v-for="(part, i) in pathParts(et.url)" :key="i"><wbr v-if="i" />{{ part }}</template></p>
                  </div>
                  <UiButton
                    variant="quiet"
                    size="sm"
                    icon="lucide-copy"
                    class="-me-2 shrink-0"
                    :label="copied === et.name ? __('Link copied') : __('Copy link')"
                    :aria-label="copied === et.name ? __('Link copied') : __('Copy link to {0}', [et.title])"
                    :data-testid="'copy-' + et.name"
                    @click="copy(et.url, et.name)"
                  />
                </li>
              </ul>
              <div v-else data-testid="event-types-empty">
                <h3 class="text-sm font-semibold text-ink">{{ __('Create your first event type') }}</h3>
                <p class="mt-1 text-sm text-ink-2">{{ __('An event type is a kind of meeting people can book, like a 30 minute intro call.') }}</p>
                <UiButton class="mt-4" variant="secondary" to="/event-types" :label="__('Create event type')" data-testid="event-types-create" />
              </div>
              <div v-if="copyFailed" class="mt-3" data-testid="copy-failed">
                <p role="alert" class="mb-2 text-sm text-ink">{{ __('Could not copy. Select the text and copy it yourself.') }}</p>
                <UiInput :model-value="copyFailed" :label="__('Link')" readonly data-testid="copy-failed-text" @focus="selectAll" />
              </div>
              <UiLink v-if="moreLinks || links.length" to="/event-types" standalone class="mt-2 text-sm" data-testid="all-event-types">{{ __('All event types') }}</UiLink>
            </div>
          </section>
        </div>
      </div>
    </div>
  </UiDataState>

  <UiAlertDialog
    v-if="declining"
    :open="!!declining"
    :title="__('Decline this request?')"
    :description="__('{0} gets an email that the request is declined, and the time is free again.', [declining?.invitee_name || ''])"
    :confirm-label="__('Decline request')"
    :cancel-label="__('Keep request')"
    :loading="declineBusy"
    confirm-testid="decline-confirm"
    cancel-testid="dashboard-decline-keep"
    data-testid="dashboard-decline-dialog"
    @update:open="(v: boolean) => !v && (declining = null)"
    @confirm="confirmDecline"
  >
    <UiTextarea
      v-model="reason"
      :label="__('Message to the invitee')"
      optional
      :rows="3"
      maxlength="500"
      data-testid="decline-reason"
    />
    <p v-if="declineError" role="alert" class="mt-3 text-sm text-danger" data-testid="decline-error">{{ declineError }}</p>
  </UiAlertDialog>
</template>
