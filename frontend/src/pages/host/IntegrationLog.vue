<script setup lang="ts">
// Activity log (admin; ux spec 44 section 6.10, plan 40 S-12). Every outside effect is a Scheduler Job row: filter by
// provider, status and booking ID, retry a failure (the row reads "Queued" in place; no toast), page through with
// UiPagination. The subtitle is the one-line admin note (ADM-06). A host never reaches this page: the router sends
// them to /forbidden (meta.admin) and the API answers 403, which shows the forbidden state.
// The six states go through UiDataState: loading (nothing for a second, then the table's outline), empty (no activity
// yet, or nothing matches the filters with Clear filters), error, forbidden, offline, ready.
import { settingsTo } from '@/lib/settingsLink'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { __ } from '@/i18n'
import { UiButton, UiDataState, UiEmptyState, UiInput, UiPagination, UiSelect, UiSkeleton, UiVisuallyHidden, stateOf } from '@/components/ui'
import PageHeader from '@/components/common/PageHeader.vue'
import JobLogTable, { type JobRow } from '@/components/host/integrations/JobLogTable.vue'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { toast } from '@/lib/toast'

const PAGE_SIZE = 20
// Sending: a booking email handed to the mail server and not confirmed sent yet (R-05)
const STATUSES = ['Queued', 'Running', 'Retrying', 'Sending', 'Sent', 'Failed', 'Dead', 'Skipped']
const route = useRoute()
const provider = ref('')
// The dashboard's "booking emails were not delivered" warning opens the log on the failed rows (?status=Failed).
const status = ref(STATUSES.includes(String(route.query.status || '')) ? String(route.query.status) : '')
const booking = ref('')
const page = ref(1)
const rows = ref<JobRow[] | null>(null)
const total = ref(0)
const loading = ref(true)
const error = ref<unknown>(null)
const busy = ref<string | null>(null)

const providerOptions = computed(() => [
  { value: '', label: __('All providers') },
  { value: 'email', label: __('Email') },
  { value: 'google', label: 'Google' },
  { value: 'webhook', label: __('Webhooks') },
])
const statusOptions = computed(() => [{ value: '', label: __('All statuses') }, ...STATUSES.map((s) => ({ value: s, label: __(s) }))])
const filtered = computed(() => !!(provider.value || status.value || booking.value.trim()))
// Owner, 12 Dec 2026: say what the log is and how long it keeps entries (Workspace setting, 7 days by default).
const note = () =>
  __("Every booking email, calendar step and webhook for the whole workspace, with its result. Finished entries are removed after the days set in Workspace (7 by default).")
const detail = computed(() => ((error.value as { code?: string } | null)?.code ? errorMessage(error.value) : ''))
const state = computed(() => stateOf({ loading: loading.value, data: rows.value, error: error.value }))

let seq = 0
async function load() {
  const mine = ++seq
  loading.value = true
  error.value = null
  try {
    const r = await api.get<{ rows: JobRow[]; total: number }>('integrations.list_jobs', {
      booking_uid: booking.value.trim(),
      provider: provider.value,
      status: status.value,
      page: page.value,
    })
    if (mine !== seq) return
    rows.value = r.rows || []
    total.value = r.total || 0
  } catch (e) {
    if (mine !== seq) return
    error.value = e
    rows.value = null
  } finally {
    if (mine === seq) loading.value = false
  }
}
onMounted(load)
watch([provider, status], () => {
  page.value = 1
  load()
})
let timer: ReturnType<typeof setTimeout> | undefined
watch(booking, () => {
  clearTimeout(timer)
  timer = setTimeout(() => {
    page.value = 1
    load()
  }, 350)
})
function search() {
  clearTimeout(timer)
  page.value = 1
  load()
}
function go(p: number) {
  page.value = p
  load()
}
function clearFilters() {
  clearTimeout(timer)
  provider.value = ''
  status.value = ''
  booking.value = ''
  page.value = 1
  load()
}
async function retry(r: JobRow) {
  busy.value = r.name
  try {
    const row = await api.post<JobRow>('integrations.retry_job', { name: r.name })
    rows.value = (rows.value || []).map((x) => (x.name === r.name ? row : x))
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    busy.value = null
  }
}
</script>

<template>
  <div data-testid="page-activity-log">
    <PageHeader
      :title="__('Activity log')"
      :subtitle="note()"
      :back="{ label: __('Calendars and apps'), to: settingsTo('integrations'), testid: 'log-back' }"
    />

    <section class="grid gap-4" :aria-label="__('Integration activity')">
      <div class="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-[repeat(3,minmax(0,14rem))_auto]">
        <UiSelect v-model="provider" :label="__('Provider')" :options="providerOptions" data-testid="filter-provider" />
        <UiSelect v-model="status" :label="__('Status')" :options="statusOptions" data-testid="filter-status" />
        <UiInput v-model="booking" :label="__('Booking ID')" type="search" autocomplete="off" spellcheck="false" data-testid="filter-booking" @keydown.enter.prevent="search" />
        <div class="flex flex-wrap gap-2">
          <UiButton variant="quiet" icon="lucide-refresh-cw" :label="__('Refresh')" :loading="loading && !!rows" data-testid="log-refresh" @click="load" />
          <UiButton v-if="filtered" variant="quiet" :label="__('Clear filters')" data-testid="log-clear-filters" @click="clearFilters" />
        </div>
      </div>

      <UiDataState :state="state" :label="__('The activity log')" data-testid="log-state" @retry="load">
        <template #loading>
          <div data-testid="log-loading">
            <UiVisuallyHidden>{{ __('Loading {0}', [__('Activity log')]) }}</UiVisuallyHidden>
            <UiSkeleton :rows="8" height="h-10" :delay="1000" :announce="false" />
          </div>
        </template>
        <template #error="{ retry: again }">
          <div role="alert" class="max-w-[30rem] py-2" data-testid="log-error">
            <h2 class="text-md font-semibold text-ink">{{ __('The activity log did not load') }}</h2>
            <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
            <p v-if="detail" class="mt-1 text-sm text-ink-2">{{ detail }}</p>
            <UiButton class="mt-4" :label="__('Try again')" @click="again" />
          </div>
        </template>
        <template #empty>
          <UiEmptyState v-if="filtered" :panel="false" icon="lucide-list-filter" :title="__('Nothing matches these filters')" data-testid="log-empty">
            {{ __('Try other filters.') }}
            <div class="mt-4"><UiButton :label="__('Clear filters')" data-testid="log-empty-clear" @click="clearFilters" /></div>
          </UiEmptyState>
          <UiEmptyState v-else :panel="false" icon="lucide-list-checks" :title="__('No activity yet')" data-testid="log-empty">
            {{ __('Steps appear here after the first booking: emails, calendar events, meetings and webhooks.') }}
          </UiEmptyState>
        </template>

        <JobLogTable :rows="rows || []" :busy="busy" @retry="retry" />
        <UiPagination
          class="mt-4"
          :page="page"
          :total="total"
          :items-per-page="PAGE_SIZE"
          :disabled="loading"
          prev-testid="log-prev"
          next-testid="log-next"
          data-testid="log-pages"
          @update:page="go"
        />
      </UiDataState>
    </section>
  </div>
</template>
