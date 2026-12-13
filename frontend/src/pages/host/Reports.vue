<script setup lang="ts">
// Reports (ux spec 44 section 6.5, plan S-07, R-APP-10; page T-34, charts T-44). The range as the subtitle and one
// note line (zone and the period compared with); a filter row (Period with a custom range, Team, Host, Event type,
// each only when the viewer may filter by it) with "Export CSV" at its inline end; then the figures row (five
// figures, each with its change against the previous equal period in words), "Bookings over time" (UiTabs "Per day",
// "Per week" around the T-44 bar chart), "Busiest times" (the T-44 heatmap) beside "By event type", and "By host" for
// admins and team leads. Who sees what is decided by the server (api/reports.py); the filters only mirror it. Dates
// are in the viewer's time zone. The six states go through UiDataState; a failed reload keeps the report on screen
// and says so above it. No colour literal here: the charts draw from the tokens (T-44), the page uses kit parts only.
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import DateFilter from '@/components/host/DateFilter.vue'
import BookingsChart, { type SeriesPoint } from '@/components/host/reports/BookingsChart.vue'
import BreakdownTable, { type BreakdownRow } from '@/components/host/reports/BreakdownTable.vue'
import Heatmap from '@/components/host/reports/Heatmap.vue'
import { UiButton, UiDataState, UiPanel, UiSelect, UiSkeleton, UiTabs, UiVisuallyHidden, stateOf, toast, type UiTab } from '@/components/ui'
import { api } from '@/api'
import { __, plural } from '@/i18n'
import { errorMessage } from '@/lib/errors'

interface Kpi {
  value: number
  previous: number
}
interface Report {
  scope: 'admin' | 'manager' | 'host'
  period: { preset: string; from: string; to: string; days: number; previous_from: string; previous_to: string; zone: string }
  kpis: Record<'total' | 'held' | 'cancelled' | 'no_show' | 'pending' | 'declined' | 'cancel_rate' | 'no_show_rate', Kpi>
  grain: 'day' | 'week'
  series: SeriesPoint[]
  by_event_type: { event_type: string; title: string; color: string; total: number; held: number; cancelled: number; no_show: number; share: number }[]
  by_host: { host: string; display_name: string; total: number; held: number; cancelled: number; no_show: number; share: number }[]
  heatmap: number[][]
  export_limit: number
}
interface Option {
  value: string
  label: string
}
interface Filters {
  scope: 'admin' | 'manager' | 'host'
  event_types: Option[]
  teams: Option[]
  hosts: Option[]
}

const route = useRoute()
const PRESETS = ['this_month', 'last_month', 'last_30', 'last_90', 'this_year', 'custom']
const q = (k: string) => String(route.query[k] || '')
const period = ref(PRESETS.includes(q('period')) ? q('period') : 'this_month')
const dateFrom = ref(q('from'))
const dateTo = ref(q('to'))
const eventType = ref('')
const team = ref('')
const host = ref('')

const report = ref<Report | null>(null)
const filters = ref<Filters | null>(null)
const loading = ref(true)
const error = ref<unknown>(null)
const exporting = ref(false)

const periodOptions = computed(() => [
  { label: __('This month'), value: 'this_month' },
  { label: __('Last month'), value: 'last_month' },
  { label: __('Last 30 days'), value: 'last_30' },
  { label: __('Last 90 days'), value: 'last_90' },
  { label: __('This year'), value: 'this_year' },
  { label: __('Custom range'), value: 'custom' },
])
const all = (label: string, rows?: Option[]) => [{ label, value: '' }, ...(rows || [])]
const showTeam = computed(() => !!filters.value && !!filters.value.teams.length && filters.value.scope !== 'host')
const showHost = computed(() => (filters.value?.scope || report.value?.scope) !== 'host' && !!filters.value?.hosts.length)
const ready = computed(() => period.value !== 'custom' || (!!dateFrom.value && !!dateTo.value && dateFrom.value <= dateTo.value))
const filtered = computed(() => !!(eventType.value || team.value || host.value))

function args() {
  return {
    period: period.value,
    date_from: period.value === 'custom' ? dateFrom.value : '',
    date_to: period.value === 'custom' ? dateTo.value : '',
    event_type: eventType.value,
    team: team.value,
    host: host.value,
  }
}

let seq = 0
async function load() {
  if (!ready.value) return
  const mine = ++seq
  loading.value = true
  error.value = null
  try {
    const r = await api.get<Report>('reports.get_report', args())
    if (mine !== seq) return
    report.value = r
  } catch (e) {
    if (mine !== seq) return
    error.value = e
  } finally {
    if (mine === seq) loading.value = false
  }
}
watch([period, dateFrom, dateTo, eventType, team, host], load)
onMounted(() => {
  load()
  api
    .get<Filters>('reports.get_report_filters')
    .then((f) => (filters.value = f))
    .catch(() => {
      // the filters stay hidden; the report itself shows any error
    })
})

const empty = computed(() => !!report.value && report.value.kpis.total.value === 0)
const state = computed(() => stateOf({ loading: loading.value, data: report.value, error: error.value }, () => empty.value))

function clearFilters() {
  eventType.value = ''
  team.value = ''
  host.value = ''
}
const emptyAction = computed(() => {
  if (filtered.value) return { label: __('Clear filters'), run: clearFilters }
  if (period.value === 'last_90' || period.value === 'this_year') return null
  return { label: __('Show the last 90 days'), run: () => (period.value = 'last_90') }
})

// -- figures --------------------------------------------------------------------------------------------------

const nf = new Intl.NumberFormat()
const pct = (v: number) => (v * 100).toFixed(v > 0 && v < 0.1 ? 1 : 0) + '%'
type Trend = 'up' | 'down' | 'flat' | 'new'
interface Figure {
  key: string
  label: string
  value: string
  sub?: string
  subTestid?: string
  delta: { text: string; trend: Trend; good: boolean | null }
  testid: string
}
// The change in words ("Up 50% vs previous"), so it is never told by colour or an arrow alone.
function delta(cur: number, prev: number, higherIsBetter: boolean, rate = false): Figure['delta'] {
  if (rate) {
    const pp = Math.round((cur - prev) * 1000) / 10
    if (!pp) return { text: __('No change vs previous'), trend: 'flat', good: null }
    const amount = plural(Math.abs(pp), '{0} point', '{0} points', nf.format(Math.abs(pp)))
    return {
      text: pp > 0 ? __('Up {0} vs previous', [amount]) : __('Down {0} vs previous', [amount]),
      trend: pp > 0 ? 'up' : 'down',
      good: pp > 0 === higherIsBetter,
    }
  }
  if (cur === prev) return { text: __('No change vs previous'), trend: 'flat', good: null }
  if (!prev) return { text: __('New'), trend: 'new', good: null }
  const p = Math.abs(Math.round(((cur - prev) / prev) * 100)) + '%'
  return { text: cur > prev ? __('Up {0} vs previous', [p]) : __('Down {0} vs previous', [p]), trend: cur > prev ? 'up' : 'down', good: cur > prev === higherIsBetter }
}
const figures = computed<Figure[]>(() => {
  const k = report.value?.kpis
  if (!k) return []
  return [
    // The pending count (its own figure until the redesign, testid kpi-pending kept, plan 8.2.4) is the line under
    // Bookings, so the row stays at five figures (ux spec 6.5) and the number is still on the page.
    {
      key: 'total',
      label: __('Bookings'),
      value: nf.format(k.total.value),
      sub: __('{0} pending', [nf.format(k.pending.value)]),
      subTestid: 'kpi-pending',
      delta: delta(k.total.value, k.total.previous, true),
      testid: 'kpi-total',
    },
    { key: 'held', label: __('Meetings held'), value: nf.format(k.held.value), delta: delta(k.held.value, k.held.previous, true), testid: 'kpi-held' },
    {
      key: 'cancelled',
      label: __('Cancelled'),
      value: nf.format(k.cancelled.value),
      sub: __('{0} of bookings', [pct(k.cancel_rate.value)]),
      delta: delta(k.cancel_rate.value, k.cancel_rate.previous, false, true),
      testid: 'kpi-cancelled',
    },
    {
      key: 'no_show',
      label: __('No-shows'),
      value: nf.format(k.no_show.value),
      sub: __('{0} of meetings', [pct(k.no_show_rate.value)]),
      delta: delta(k.no_show_rate.value, k.no_show_rate.previous, false, true),
      testid: 'kpi-no-show',
    },
    { key: 'declined', label: __('Declined or expired'), value: nf.format(k.declined.value), delta: delta(k.declined.value, k.declined.previous, false), testid: 'kpi-declined' },
  ]
})
const TREND_ICON: Record<Trend, string> = { up: 'lucide-trending-up', down: 'lucide-trending-down', flat: 'lucide-minus', new: 'lucide-plus' }
const trendTone = (g: boolean | null) => (g === null ? 'text-ink-2' : g ? 'text-ok' : 'text-danger')

// -- bookings over time ----------------------------------------------------------------------------------------

const grain = ref<'day' | 'week'>('day')
watch(
  () => report.value?.grain,
  (g) => {
    if (g === 'week') grain.value = 'week'
  },
)
const grainTabs = computed<UiTab[]>(() => [
  { value: 'day', label: __('Per day'), disabled: report.value?.grain === 'week', disabledReason: __('Pick a shorter period to see each day.') },
  { value: 'week', label: __('Per week') },
])
// Weeks start on Monday, as the server's own weekly series does (api/reports.py).
function mondayOf(iso: string): string {
  const d = new Date(iso + 'T00:00:00Z')
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7))
  return d.toISOString().slice(0, 10)
}
const weekly = computed<SeriesPoint[]>(() => {
  const r = report.value
  if (!r) return []
  if (r.grain === 'week') return r.series
  const out = new Map<string, SeriesPoint>()
  for (const s of r.series) {
    const k = mondayOf(s.date)
    const w = out.get(k) || { date: k, count: 0, cancelled: 0 }
    w.count += s.count
    w.cancelled += s.cancelled
    out.set(k, w)
  }
  return [...out.values()]
})

const byEvent = computed<BreakdownRow[]>(() => (report.value?.by_event_type || []).map((r) => ({ key: r.event_type, label: r.title, ...r })))
const byHost = computed<BreakdownRow[]>(() => (report.value?.by_host || []).map((r) => ({ key: r.host, label: r.display_name, ...r })))

const dayFmt = (iso: string, year = false) =>
  new Intl.DateTimeFormat(undefined, { timeZone: 'UTC', day: 'numeric', month: 'long', ...(year ? { year: 'numeric' } : {}) }).format(new Date(iso + 'T12:00:00Z'))
const rangeText = computed(() => {
  const p = report.value?.period
  return p ? __('{0} to {1}', [dayFmt(p.from), dayFmt(p.to, true)]) : ''
})
const compareText = computed(() => {
  const p = report.value?.period
  return p ? __('{0} to {1}', [dayFmt(p.previous_from), dayFmt(p.previous_to, true)]) : ''
})
const clipped = computed(() => !!report.value && report.value.kpis.total.value > report.value.export_limit)

// -- export -----------------------------------------------------------------------------------------------------

async function exportCsv() {
  if (exporting.value || !ready.value) return
  exporting.value = true
  try {
    const qs = new URLSearchParams(Object.entries(args()).filter(([, v]) => v) as [string, string][])
    const res = await window.fetch('/api/method/benchpress_scheduler.api.reports.export_csv?' + qs, { credentials: 'same-origin', headers: { Accept: 'text/csv' } })
    if (!res.ok) {
      let msg = ''
      try {
        msg = JSON.parse(JSON.parse((await res.json())._server_messages || '[]')[0]).message
      } catch {
        // the plain message below
      }
      throw new Error(msg || __('The export could not be created. Try again.'))
    }
    const name = /filename="?([^";]+)"?/.exec(res.headers.get('Content-Disposition') || '')?.[1] || 'bookings.csv'
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a')
    a.href = url
    a.download = name
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 2000)
    // No success toast: the browser shows its own download (ux spec 44 section 10, row 25).
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <PageHeader :title="__('Reports')" :subtitle="rangeText || undefined">
    <template #actions><WatchVideo video="reports" /></template>
  </PageHeader>
  <p v-if="report" class="-mt-4 mb-6 text-sm text-ink-2" data-testid="report-note">
    {{ __('Dates are in {0}. Changes compare with {1}.', [report.period.zone, compareText]) }}
    <template v-if="clipped">{{ ' ' + plural(report.export_limit, 'The CSV export holds the first {0} booking.', 'The CSV export holds the first {0} bookings.', nf.format(report.export_limit)) }}</template>
  </p>

  <div class="mb-8 flex flex-wrap items-end gap-x-4 gap-y-3" data-testid="report-filters">
    <div class="w-full sm:w-48">
      <UiSelect v-model="period" :label="__('Period')" :options="periodOptions" data-testid="filter-period" />
    </div>
    <template v-if="period === 'custom'">
      <DateFilter v-model="dateFrom" :label="__('From')" />
      <DateFilter v-model="dateTo" :label="__('To')" />
    </template>
    <div v-if="showTeam" class="w-full sm:w-48">
      <UiSelect v-model="team" :label="__('Team')" :options="all(__('All teams'), filters?.teams)" data-testid="filter-team" />
    </div>
    <div v-if="showHost" class="w-full sm:w-48">
      <UiSelect v-model="host" :label="__('Host')" :options="all(__('All hosts'), filters?.hosts)" data-testid="filter-host" />
    </div>
    <div v-if="filters?.event_types.length" class="w-full sm:w-52">
      <UiSelect v-model="eventType" :label="__('Event type')" :options="all(__('All event types'), filters.event_types)" data-testid="filter-event-type" />
    </div>
    <UiButton
      class="sm:ms-auto"
      icon="lucide-download"
      :loading="exporting"
      :loading-text="__('Exporting')"
      :disabled="!ready || !report || empty"
      :label="__('Export CSV')"
      data-testid="export-csv"
      @click="exportCsv"
    />
  </div>

  <p v-if="!ready" class="text-sm text-ink-2" data-testid="report-pick-dates">{{ __('Pick a start and an end date to see the report.') }}</p>

  <UiDataState
    v-else
    :state="state"
    :label="__('The report')"
    :forbidden-text="__('Your role cannot see reports. Ask a Scheduler admin in your workspace for access.')"
    data-testid="report-state"
    @retry="load"
  >
    <template #loading>
      <UiVisuallyHidden>{{ __('Loading {0}', [__('Reports')]) }}</UiVisuallyHidden>
      <div class="grid gap-8" aria-hidden="true" data-testid="report-loading">
        <div class="grid grid-cols-2 gap-6 sm:grid-cols-5"><UiSkeleton v-for="i in 5" :key="i" :rows="1" height="h-16" :delay="1000" :announce="false" /></div>
        <UiSkeleton :rows="1" height="h-72" :delay="1000" :announce="false" />
        <div class="grid gap-6 xl:grid-cols-2">
          <UiSkeleton :rows="1" height="h-56" :delay="1000" :announce="false" />
          <UiSkeleton :rows="1" height="h-56" :delay="1000" :announce="false" />
        </div>
      </div>
    </template>

    <template #error>
      <div role="alert" class="max-w-[30rem] py-2" data-testid="report-error">
        <h2 class="text-md font-semibold text-ink">{{ __('The report did not load') }}</h2>
        <!-- M10 (CEO-R, T-51): this state is a server failure; a lost connection is the offline state. -->
        <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
        <UiButton class="mt-4" :label="__('Try again')" data-testid="report-retry" @click="load" />
      </div>
    </template>

    <template #empty>
      <div class="max-w-[30rem] py-2" data-testid="report-empty">
        <h2 class="text-md font-semibold text-ink">{{ __('No bookings in this period') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('Try a longer period or clear the filters. Bookings show here as soon as someone books.') }}</p>
        <UiButton v-if="emptyAction" class="mt-4" :label="emptyAction.label" data-testid="report-empty-action" @click="emptyAction.run" />
      </div>
    </template>

    <div v-if="report" class="grid grid-cols-1 gap-8" :class="loading ? 'opacity-60' : ''" data-testid="report" :aria-busy="loading ? 'true' : undefined">
      <div v-if="error" role="alert" class="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-control bg-danger-soft px-4 py-3 text-sm text-ink" data-testid="report-error">
        <span class="font-medium">{{ __('The report did not load. The figures below are from before.') }}</span>
        <UiButton size="sm" :label="__('Try again')" @click="load" />
      </div>

      <dl class="flex flex-wrap gap-x-10 gap-y-6" data-testid="kpis">
        <div v-for="f in figures" :key="f.key" class="flex min-w-[8.5rem] flex-col" :data-testid="f.testid">
          <dt class="order-2 text-sm text-ink-2">{{ f.label }}</dt>
          <dd class="order-1 text-xl font-semibold tabular-nums text-ink" data-testid="kpi-value">{{ f.value }}</dd>
          <dd v-if="f.sub" class="order-3 text-sm tabular-nums text-ink-2" :data-testid="f.subTestid">{{ f.sub }}</dd>
          <dd class="order-4 mt-1 flex items-center gap-1.5 text-sm tabular-nums text-ink-2" data-testid="kpi-delta">
            <span class="size-4 shrink-0" :class="[TREND_ICON[f.delta.trend], trendTone(f.delta.good)]" aria-hidden="true"></span>{{ f.delta.text }}
          </dd>
        </div>
      </dl>

      <UiPanel :title="__('Bookings over time')" data-testid="chart-panel">
        <UiTabs v-model="grain" :tabs="grainTabs" variant="segmented" :aria-label="__('Bookings over time')">
          <template #tab-day>
            <div class="pt-4"><BookingsChart :series="report.series" grain="day" /></div>
          </template>
          <template #tab-week>
            <div class="pt-4"><BookingsChart :series="weekly" grain="week" /></div>
          </template>
        </UiTabs>
      </UiPanel>

      <div class="grid grid-cols-1 items-start gap-6 2xl:grid-cols-2">
        <UiPanel :title="__('Busiest times')" data-testid="busiest">
          <!-- T-44: Heatmap draws its own legend (each ramp step with its counts; in dark mode more is lighter, not darker) -->
          <Heatmap :grid="report.heatmap" />
        </UiPanel>
        <UiPanel :title="__('By event type')" data-testid="by-event-type">
          <BreakdownTable :rows="byEvent" :first-column="__('Event type')" testid="event-table" />
        </UiPanel>
      </div>

      <UiPanel v-if="report.by_host.length" :title="__('By host')" data-testid="by-host">
        <BreakdownTable :rows="byHost" :first-column="__('Host')" testid="host-table" />
      </UiPanel>
    </div>
  </UiDataState>
</template>
