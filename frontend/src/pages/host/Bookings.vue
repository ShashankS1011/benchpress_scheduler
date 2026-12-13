<script setup lang="ts">
// Bookings (plan 40 S-06, ux spec 44 section 6.4): tabs Upcoming / Pending (with the number waiting) / Past /
// Cancelled, filters (search, event type, host for team leads and admins, From and To dates), a paged table, and the
// side sheet as the child route /bookings/:uid. ?tab=pending (any of the four) opens that tab directly (the
// dashboard's "requests to answer" figure, 44 section 2.6).
// States through UiDataState: loading (nothing for a second, then a skeleton), empty (per tab, or "no match" with
// Clear filters), error ("Bookings did not load" with Try again), forbidden (403: the tabs and filters are hidden),
// offline (never loaded while offline), ready. Accept and Decline on Pending rows keep their success toasts (ux spec
// section 10 rows 28 and 29: the row leaves the open tab); Decline asks first through UiAlertDialog.
// The server decides which rows a person sees: a host gets their own and their teams' bookings, an admin all.
// Below 640 px (53-design-review R1-05) only Search stays above the list; Event type, Host, From and To move into a
// bottom sheet (UiDrawer) behind a "Filters" button that counts the active ones, so the first booking is in view.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import BookingTable, { type BookingRow } from '@/components/host/BookingTable.vue'
import DateFilter from '@/components/host/DateFilter.vue'
import { absoluteUrl, useCopy } from '@/components/host/eventtype/clipboard'
import {
  UiAlertDialog,
  UiButton,
  UiCombobox,
  UiDataState,
  UiDrawer,
  UiEmptyState,
  UiInput,
  UiPagination,
  UiSelect,
  UiTabs,
  UiTextarea,
  failureState,
  toast,
} from '@/components/ui'
import type { UiDataStatus, UiTab } from '@/components/ui'
import { api } from '@/api'
import { __, plural } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { useHostSearch } from '@/lib/hostSearch'
import { groupBySlot, zoneLabel } from '@/lib/when'
import { isAdmin } from '@/stores/session'
import { connection } from '@/stores/ui'

const PAGE = 20
const TABS = ['upcoming', 'pending', 'past', 'cancelled']
const route = useRoute()
const tab = ref(TABS.includes(String(route.query.tab)) ? String(route.query.tab) : 'upcoming')
const eventType = ref('')
const host = ref('')
const dateFrom = ref('')
const dateTo = ref('')
const search = ref('')
const page = ref(1)

const rows = ref<BookingRow[]>([])
const total = ref(0)
// The server counts at most 10,000 bookings of a list (like Frappe's list view, "1,000+"); more shows as "10,000+".
const capped = ref(false)
const loading = ref(true)
const loaded = ref(false)
const error = ref<any>(null)
const pendingCount = ref<number | null>(null)
const eventTypes = ref<{ label: string; value: string }[]>([])
const myLinks = ref<{ title: string; url: string }[]>([])
// A host filter that finds hosts as the person types: a workspace can have a thousand
const hostSearch = useHostSearch()
const hostChoice = computed({
  get: () => host.value || null,
  set: (value: string | number | null) => {
    host.value = value ? String(value) : ''
    hostSearch.remember(hostSearch.options().find((option) => option.value === value))
  },
})
const canFilterHost = ref(isAdmin())

const tabs = computed<UiTab[]>(() => [
  { value: 'upcoming', label: __('Upcoming') },
  { value: 'pending', label: __('Pending') },
  { value: 'past', label: __('Past') },
  { value: 'cancelled', label: __('Cancelled') },
])
const forbidden = computed(() => error.value?.status === 403)
const filtered = computed(() => !!(eventType.value || host.value || dateFrom.value || dateTo.value || search.value))
// The filters in the phone sheet that are set (Search stays outside it).
const sheetFilters = computed(() => [eventType.value, host.value, dateFrom.value, dateTo.value].filter(Boolean).length)

// Phone layout: below 640 px (Tailwind `sm`) the four filters live in the sheet; it closes when the window widens.
const mqPhone = window.matchMedia('(max-width: 639.98px)')
const phone = ref(mqPhone.matches)
const filtersOpen = ref(false)
function onPhoneChange() {
  phone.value = mqPhone.matches
  if (!phone.value) filtersOpen.value = false
}
mqPhone.addEventListener?.('change', onPhoneChange)
onBeforeUnmount(() => mqPhone.removeEventListener?.('change', onPhoneChange))
const state = computed<UiDataStatus>(() => {
  if (rows.value.length) return 'ready'
  if (error.value) return failureState(error.value)
  if (loading.value) return 'loading'
  if (!loaded.value && connection.offline) return 'offline'
  return 'empty'
})
const EMPTY: Record<string, { title: string; line: string; icon: string }> = {
  upcoming: { title: __('No upcoming bookings'), line: __('When someone books one of your links, it shows here.'), icon: 'lucide-calendar' },
  pending: { title: __('No requests waiting'), line: __('Requests show here when an event type needs your confirmation.'), icon: 'lucide-inbox' },
  past: { title: __('No past bookings'), line: __('Meetings move here after they end.'), icon: 'lucide-history' },
  cancelled: { title: __('No cancelled bookings'), line: __('Cancelled and declined bookings show here.'), icon: 'lucide-calendar-x' },
}
const empty = computed(() => EMPTY[tab.value] || EMPTY.upcoming)

// The footer counts what the table lists (48-ceo-review M4, 47-finish-review host 4): the server counts one booking per
// seat, the table shows a group meeting's seats as one row. When they differ it says both, "3 meetings, 5 bookings";
// with more than one page the meetings are those on this page.
const meetings = computed(() => groupBySlot(rows.value as never[]).length)
const totalText = computed(() => {
  const bookings = capped.value
    ? __('{0}+ bookings', [total.value.toLocaleString()])
    : plural(total.value, '{0} booking', '{0} bookings')
  if (meetings.value === rows.value.length) return bookings
  const shown = plural(meetings.value, '{0} meeting', '{0} meetings')
  return total.value > rows.value.length ? __('{0} on this page, {1} in all', [shown, bookings]) : __('{0}, {1}', [shown, bookings])
})

let seq = 0
async function load() {
  const mine = ++seq
  loading.value = true
  error.value = null
  try {
    const r = await api.get<{ rows: BookingRow[]; total: number; total_capped?: boolean }>('host.list_bookings', {
      tab: tab.value,
      event_type: eventType.value,
      host: host.value,
      date_from: dateFrom.value,
      date_to: dateTo.value,
      search: search.value.trim(),
      page: page.value,
      page_size: PAGE,
    })
    if (mine !== seq) return
    rows.value = Array.isArray(r?.rows) ? r.rows : []
    total.value = Number(r?.total || 0)
    capped.value = Boolean(r?.total_capped)
    loaded.value = true
  } catch (e) {
    if (mine !== seq) return
    error.value = e
    rows.value = []
    total.value = 0
    capped.value = false
  } finally {
    if (mine === seq) loading.value = false
  }
}
// The number waiting on the Pending tab: the same list call, one row, no filters.
async function loadPending() {
  try {
    const r = await api.get<{ total: number }>('host.list_bookings', { tab: 'pending', page: 1, page_size: 1 })
    pendingCount.value = Number(r?.total || 0)
  } catch {
    pendingCount.value = null
  }
}
function reload() {
  load()
  loadPending()
}

// A new filter starts again at page 1; the page watcher loads, or load() runs when already on page 1.
function firstPage() {
  if (page.value !== 1) page.value = 1
  else load()
}
let timer: ReturnType<typeof setTimeout> | undefined
watch(search, () => {
  clearTimeout(timer)
  timer = setTimeout(firstPage, 300)
})
watch([tab, eventType, host, dateFrom, dateTo], firstPage)
watch(page, load)
onBeforeUnmount(() => clearTimeout(timer))

function clearFilters() {
  eventType.value = host.value = dateFrom.value = dateTo.value = search.value = ''
}

onMounted(async () => {
  reload()
  // Admins filter by every event type; the "Copy a link" action of the empty Upcoming tab needs the viewer's own.
  const scopes = isAdmin() ? ['all', 'mine'] : ['mine', 'team']
  Promise.all(scopes.map((scope) => api.get<any[]>('host.list_event_types', { scope }).catch(() => [] as any[]))).then((lists) => {
    const seen = new Set<string>()
    const out: { label: string; value: string }[] = []
    for (const e of lists.flat()) {
      if (e && !seen.has(e.name)) {
        seen.add(e.name)
        out.push({ label: e.title, value: e.name })
      }
    }
    eventTypes.value = out
    const own = lists[scopes.indexOf('mine')] || []
    myLinks.value = own.filter((e) => e && e.is_active && e.url).map((e) => ({ title: e.title, url: e.url }))
  })
  try {
    const teams = isAdmin() ? [] : await api.get<any[]>('host.list_teams')
    if (isAdmin() || (teams || []).some((t) => t.can_manage)) {
      canFilterHost.value = true
      hostSearch.search('')
    }
  } catch {
    // the host filter just stays hidden
  }
})

// "Copy a link" on the empty Upcoming tab: the first of the viewer's own active links. The result shows on the
// button for 4 s; a blocked clipboard selects the link so it can be copied by hand (ux spec 6.18). No toast.
const { copied, failed, copy } = useCopy()
const linkEl = ref<HTMLElement | null>(null)
const firstLink = computed(() => (myLinks.value[0] ? absoluteUrl(myLinks.value[0].url) : ''))
function copyLink() {
  if (firstLink.value) copy(firstLink.value, linkEl.value)
}

// Accept and Decline on Pending rows.
const declining = ref<BookingRow | null>(null)
const reason = ref('')
const busy = ref('')
const declineBusy = ref(false)
const actionError = ref('')
async function accept(r: BookingRow) {
  busy.value = r.uid
  try {
    await api.post('host.accept_booking', { uid: r.uid })
    toast.success(__('Booking accepted'))
    reload()
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    busy.value = ''
  }
}
function askDecline(r: BookingRow) {
  declining.value = r
  reason.value = ''
  actionError.value = ''
}
async function decline() {
  if (!declining.value) return
  declineBusy.value = true
  actionError.value = ''
  try {
    await api.post('host.decline_booking', { uid: declining.value.uid, reason: reason.value.trim() })
    toast.success(__('Booking declined'))
    declining.value = null
    reload()
  } catch (e) {
    actionError.value = errorMessage(e)
  } finally {
    declineBusy.value = false
  }
}
</script>

<template>
  <PageHeader :title="__('Bookings')" :subtitle="__('Times in {0}', [zoneLabel()])" subtitle-testid="zone-note">
    <template #actions><WatchVideo video="bookings" /></template>
  </PageHeader>

  <UiDataState v-if="forbidden" state="forbidden">
    <template #forbidden>
      <div class="max-w-[30rem] py-2" data-testid="bookings-forbidden">
        <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('Your role cannot see bookings. Ask a Scheduler admin in your workspace for access.') }}</p>
        <UiButton class="mt-4" to="/" :label="__('Go to Dashboard')" />
      </div>
    </template>
  </UiDataState>

  <template v-else>
    <UiTabs v-model="tab" :tabs="tabs" :aria-label="__('Booking status')">
      <template #label-pending>
        {{ __('Pending') }}
        <template v-if="pendingCount">
          <span class="rounded-control bg-sunk px-1.5 text-xs font-medium tabular-nums text-ink-2" aria-hidden="true">{{ pendingCount }}</span>
          <span class="sr-only">{{ ', ' + __('{0} waiting', [pendingCount]) }}</span>
        </template>
      </template>
      <!-- T-38 apg-tabs: the filters and the list are the selected tab's panel (role=tabpanel, labelled by its tab),
           one shared body for every tab; the data still follows `tab` in the script. -->
      <template v-for="t in tabs" :key="t.value" #[`tab-${t.value}`]>
    <div class="mt-4 flex flex-wrap items-end gap-3" data-testid="booking-filters">
      <div class="w-full sm:w-64">
        <UiInput v-model="search" :label="__('Search')" icon="lucide-search" :placeholder="__('Invitee name or email')" data-testid="booking-search" />
      </div>
      <template v-if="!phone">
        <div v-if="eventTypes.length" class="w-full sm:w-52">
          <UiSelect v-model="eventType" :label="__('Event type')" :options="[{ label: __('All event types'), value: '' }, ...eventTypes]" data-testid="filter-event-type" />
        </div>
        <div v-if="canFilterHost" class="w-full sm:w-52">
          <UiCombobox v-model="hostChoice" :label="__('Host')" :options="hostSearch.options()" :placeholder="__('All hosts')" clearable data-testid="filter-host" @search="hostSearch.search" />
        </div>
        <DateFilter v-model="dateFrom" :label="__('From')" />
        <DateFilter v-model="dateTo" :label="__('To')" />
      </template>
      <UiButton
        v-else
        variant="secondary"
        icon="lucide-sliders-horizontal"
        :label="sheetFilters ? __('Filters ({0})', [sheetFilters]) : __('Filters')"
        aria-haspopup="dialog"
        data-testid="filters-open"
        @click="filtersOpen = true"
      />
      <UiButton v-if="filtered" variant="quiet" :label="__('Clear filters')" data-testid="clear-filters" @click="clearFilters" />
    </div>

    <UiDrawer v-if="phone" v-model:open="filtersOpen" side="bottom" :title="__('Filters')" data-testid="filters-sheet">
      <div class="flex flex-col gap-4">
        <UiSelect
          v-if="eventTypes.length"
          v-model="eventType"
          :label="__('Event type')"
          :options="[{ label: __('All event types'), value: '' }, ...eventTypes]"
          data-testid="filter-event-type"
        />
        <UiCombobox v-if="canFilterHost" v-model="hostChoice" :label="__('Host')" :options="hostSearch.options()" :placeholder="__('All hosts')" clearable data-testid="filter-host" @search="hostSearch.search" />
        <DateFilter v-model="dateFrom" :label="__('From')" />
        <DateFilter v-model="dateTo" :label="__('To')" />
      </div>
      <template #footer>
        <UiButton size="touch" :label="__('Show bookings')" data-testid="filters-done" @click="filtersOpen = false" />
      </template>
    </UiDrawer>

    <div class="mt-4 rounded-surface border border-line bg-paper-2 p-4" :aria-busy="loading ? 'true' : undefined">
      <UiDataState :state="state" :label="__('Bookings')" :error="error" :rows="6" @retry="load">
        <template #empty>
          <UiEmptyState v-if="filtered" :panel="false" icon="lucide-search" :title="__('No bookings match these filters')" data-testid="bookings-empty">
            <template #actions><UiButton :label="__('Clear filters')" @click="clearFilters" /></template>
          </UiEmptyState>
          <UiEmptyState v-else :panel="false" :icon="empty.icon" :title="empty.title" data-testid="bookings-empty">
            {{ empty.line }}
            <template v-if="tab === 'upcoming'" #actions>
              <template v-if="firstLink">
                <UiButton :icon="copied ? 'lucide-check' : 'lucide-link'" :label="copied ? __('Link copied') : __('Copy a link')" aria-live="polite" @click="copyLink" />
              </template>
              <UiButton v-else to="/event-types/new" :label="__('Create an event type')" />
            </template>
          </UiEmptyState>
          <div v-if="failed && firstLink" class="px-4 pb-6 text-center text-sm text-ink-2">
            <p>{{ __('Could not copy. Select the text and copy it yourself.') }}</p>
            <p ref="linkEl" class="mt-1 break-all text-ink">{{ firstLink }}</p>
          </div>
        </template>

        <BookingTable
          :rows="rows"
          :active-uid="String(route.params.uid || '')"
          :show-host="canFilterHost"
          :busy-uid="busy"
          @accept="accept"
          @decline="askDecline"
        />
        <div class="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-ink-2">
          <span class="tabular-nums" data-testid="bookings-total">{{ totalText }}</span>
          <UiPagination v-model:page="page" :total="total" :items-per-page="PAGE" compact prev-testid="page-prev" next-testid="page-next" />
        </div>
      </UiDataState>
    </div>
      </template>
    </UiTabs>

    <RouterView v-slot="{ Component }">
      <component :is="Component" @changed="reload" />
    </RouterView>

    <UiAlertDialog
      :open="!!declining"
      :title="__('Decline this request?')"
      :description="__('{0} gets an email that the request is declined, and the time is free again.', [declining?.invitee_name || __('The invitee')])"
      :confirm-label="__('Decline request')"
      :cancel-label="__('Keep request')"
      :loading="declineBusy"
      confirm-testid="decline-yes"
      cancel-testid="decline-keep"
      data-testid="decline-dialog"
      @update:open="(v: boolean) => !v && (declining = null)"
      @confirm="decline"
    >
      <UiTextarea id="row-decline-msg" v-model="reason" :label="__('Message to the invitee')" optional :rows="3" maxlength="500" />
      <p v-if="actionError" role="alert" class="mt-3 text-sm text-danger">{{ actionError }}</p>
    </UiAlertDialog>
  </template>
</template>
