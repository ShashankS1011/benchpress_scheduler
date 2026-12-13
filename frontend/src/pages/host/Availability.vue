<script setup lang="ts">
// Availability (ux spec 44 section 6.3, plan S-05, T-34): the host's schedules. One control row (the schedule picker
// with two or more schedules, its name, its time zone, "New schedule"); then "Weekly hours" (WeeklyHours, with Save,
// the saved state and "Delete schedule" at its foot) beside "Date overrides" (DateOverrides, saved with the schedule).
// With no saved schedule the weekday preset shows under the first-run note (T3b: at most 6 clicks to save it).
// The six states go through UiDataState: loading (a skeleton in the final layout after the first second), error,
// offline, permission denied (a 403; an admin with no host profile gets the "Make me a host" words instead) and
// ready. The saved state shows beside Save ("Saved", then "Unsaved changes" after an edit); no success toast
// (ux spec 44 section 10, rows 32 and 33). Overlaps are refused by the server, whose message names the day: it shows
// beside Save and the day row is marked. Deleting a schedule asks through UiAlertDialog (section 9 row 12).
import { settingsTo } from '@/lib/settingsLink'
import { computed, onMounted, ref } from 'vue'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import DateOverrides, { type DateOverride } from '@/components/host/DateOverrides.vue'
import WeeklyHours, { type HourRange } from '@/components/host/WeeklyHours.vue'
import { UiAlertDialog, UiButton, UiCombobox, UiDataState, UiInput, UiPanel, UiSelect, UiSkeleton, UiSwitch, UiVisuallyHidden, stateOf } from '@/components/ui'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { getMyHost } from '@/lib/myHost'
import { browserZone, zoneOptions } from '@/lib/zones'
import { session } from '@/stores/session'

interface Schedule {
  name?: string
  title: string
  timezone: string
  is_default: number | boolean
  hours: HourRange[]
  overrides: DateOverride[]
}
/** A Scheduler Schedule as frappe.client.get_list answers it, with its two child tables. */
interface ScheduleDoc {
  name: string
  title: string
  timezone: string
  is_default: number
  hours?: { weekday: string; start_time: string; end_time: string }[]
  overrides?: { date_from: string; date_to?: string | null; is_unavailable: number; start_time?: string | null; end_time?: string | null }[]
}
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const SCHEDULE = 'Scheduler Schedule'
const HOUR_FIELDS = ['weekday', 'start_time', 'end_time']
const OVERRIDE_FIELDS = ['date_from', 'date_to', 'is_unavailable', 'start_time', 'end_time']

const scheduleList = createResource<ScheduleDoc[]>({ url: 'frappe.client.get_list', method: 'GET' })
const insertDoc = createResource<{ name: string }>({ url: 'frappe.client.insert' })
const setValue = createResource<{ name: string }>({ url: 'frappe.client.set_value' })
const deleteDoc = createResource({ url: 'frappe.client.delete' })

/** "9:00:00" as the screen shows it, "09:00"; the stored end of the day (23:59:59) is "24:00". */
function clock(value?: string | null): string {
  if (!value) return ''
  const [hours, minutes, seconds] = String(value).split(':')
  if (hours === '23' && minutes === '59' && seconds === '59') return '24:00'
  return `${hours.padStart(2, '0')}:${(minutes || '00').padStart(2, '0')}`
}
function fromDoc(doc: ScheduleDoc): Schedule {
  return {
    name: doc.name,
    title: doc.title,
    timezone: doc.timezone,
    is_default: doc.is_default ? 1 : 0,
    hours: (doc.hours || []).map((row) => ({ day: row.weekday, start: clock(row.start_time), end: clock(row.end_time) })),
    overrides: (doc.overrides || []).map((row) => ({
      date: row.date_from,
      ...(row.date_to && row.date_to !== row.date_from ? { date_to: row.date_to } : {}),
      is_unavailable: row.is_unavailable ? 1 : 0,
      start: clock(row.start_time),
      end: clock(row.end_time),
    })),
  }
}
/** The schedule's fields as the DocType names them; the server stores 24:00 as the end of the day. */
function toDoc(s: Schedule): Record<string, any> {
  return {
    title: s.title.trim(),
    timezone: s.timezone,
    is_default: s.is_default ? 1 : 0,
    hours: s.hours.map((row) => ({ weekday: row.day, start_time: row.start, end_time: row.end })),
    overrides: (s.overrides || []).map((row) => ({
      date_from: row.date,
      date_to: row.date_to || null,
      is_unavailable: row.is_unavailable ? 1 : 0,
      start_time: row.is_unavailable ? null : row.start || null,
      end_time: row.is_unavailable ? null : row.end || null,
    })),
  }
}

// An admin with no host profile has no schedule to edit (the server answers an empty list and refuses a save).
const noHost = !session.host

const loading = ref(!noHost)
const loadError = ref<unknown>(null)
const loaded = ref(false)
const schedules = ref<Schedule[]>([])
const current = ref<string>('')
const form = ref<Schedule>(blank())
const snapshot = ref('')
const saving = ref(false)
const saveError = ref('')
const titleError = ref('')
const errorDay = ref('')
const savedNote = ref(false)
const presetNote = ref(false)
const confirmDelete = ref(false)
const deleting = ref(false)
const deleteError = ref('')

const state = computed(() => (noHost ? 'forbidden' : stateOf({ loading: loading.value, data: loaded.value ? schedules.value : null, error: loadError.value }, false)))

function blank(): Schedule {
  return {
    title: __('Working hours'),
    timezone: browserZone(),
    is_default: 1,
    hours: DAYS.slice(0, 5).map((day) => ({ day, start: '09:00', end: '17:00' })),
    overrides: [],
  }
}
const shape = (s: Schedule) => JSON.stringify({ t: s.title, z: s.timezone, d: s.is_default ? 1 : 0, h: s.hours, o: s.overrides || [] })
function show(s: Schedule, name: string) {
  current.value = name
  form.value = JSON.parse(JSON.stringify(s))
  snapshot.value = shape(form.value)
  saveError.value = ''
  titleError.value = ''
  errorDay.value = ''
}
function select(name: string) {
  const s = schedules.value.find((x) => x.name === name)
  show(s || blank(), s ? name : '')
  savedNote.value = false
}
/** Loads the schedules. The first load shows the loading state; later ones (after a save or a delete) are quiet. */
async function load(keep?: string) {
  if (noHost) return
  if (!loaded.value) loading.value = true
  loadError.value = null
  try {
    const rows = await scheduleList.fetch({
      doctype: SCHEDULE,
      fields: ['name', 'title', 'timezone', 'is_default', { hours: HOUR_FIELDS }, { overrides: OVERRIDE_FIELDS }],
      order_by: 'is_default desc, creation asc',
      limit_page_length: 100,
    })
    schedules.value = Array.isArray(rows) ? rows.map(fromDoc) : []
    loaded.value = true
    if (!schedules.value.length) {
      show(blank(), '')
      presetNote.value = true
    } else {
      presetNote.value = false
      const pick = keep && schedules.value.some((s) => s.name === keep) ? keep : (schedules.value.find((s) => s.is_default) || schedules.value[0]).name!
      show(schedules.value.find((s) => s.name === pick)!, pick)
    }
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
  }
}
onMounted(() => load())

function newSchedule() {
  show({ ...blank(), title: __('New schedule'), is_default: 0, timezone: form.value.timezone || browserZone() }, '')
  presetNote.value = false
  savedNote.value = false
}

const scheduleOptions = computed(() => [
  ...schedules.value.map((s) => ({ value: s.name!, label: s.title + (s.is_default ? ' (' + __('default') + ')' : '') })),
  ...(current.value === '' && schedules.value.length ? [{ value: '', label: form.value.title || __('New schedule') }] : []),
])
const showPicker = computed(() => schedules.value.length > 1 || (schedules.value.length > 0 && !current.value))
const showDefault = computed(() => schedules.value.length > 1 || (schedules.value.length > 0 && !current.value))
const savedOne = computed(() => schedules.value.find((s) => s.name === current.value) || null)
const canDelete = computed(() => !!savedOne.value && !savedOne.value.is_default)
const hour12 = computed(() => (session.host?.time_format || session.settings?.time_format || '12h').replace(/\s/g, '') !== '24h')
const weekStart = computed(() => session.settings?.week_start || 'Monday')
const dirty = computed(() => loaded.value && shape(form.value) !== snapshot.value)
// An error that is not about a weekday belongs to the overrides (the server names dates there).
const overrideError = computed(() => (saveError.value && !errorDay.value && /overlap|override|\d{4}-\d{2}-\d{2}/i.test(saveError.value) ? saveError.value : ''))
const hasHours = computed(() => form.value.hours.length > 0)

function onEdit<K extends keyof Schedule>(key: K, value: Schedule[K]) {
  form.value = { ...form.value, [key]: value }
  savedNote.value = false
  if (key === 'title') titleError.value = ''
}

async function save() {
  saveError.value = ''
  titleError.value = ''
  errorDay.value = ''
  if (!form.value.title.trim()) {
    titleError.value = __('Give the schedule a name.')
    document.querySelector<HTMLElement>('[data-testid="f-title"]')?.focus()
    return
  }
  const back = form.value.hours.find((r) => r.end <= r.start)
  if (back) {
    errorDay.value = back.day
    saveError.value = __('Not saved. The end time must be after the start time on {0}.', [__(back.day)])
    return
  }
  saving.value = true
  try {
    const values = toDoc(form.value)
    const saved = current.value
      ? await setValue.submit({ doctype: SCHEDULE, name: current.value, fieldname: values })
      : await insertDoc.submit({ doc: { ...values, doctype: SCHEDULE, host: await getMyHost() } })
    await load(saved?.name || current.value)
    savedNote.value = true
  } catch (e: any) {
    const named = e?.data?.fields
    if (named && typeof named === 'object' && named.title) titleError.value = String(named.title)
    const msg = errorMessage(e)
    saveError.value = __('Not saved. {0}', [msg])
    errorDay.value = DAYS.find((d) => msg.includes(d) || msg.includes(__(d))) || ''
  } finally {
    saving.value = false
  }
}

function askDelete() {
  deleteError.value = ''
  confirmDelete.value = true
}
async function remove() {
  deleting.value = true
  deleteError.value = ''
  try {
    await deleteDoc.submit({ doctype: SCHEDULE, name: current.value })
    confirmDelete.value = false
    savedNote.value = false
    await load()
  } catch (e) {
    deleteError.value = errorMessage(e)
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <div data-testid="page-availability">
    <PageHeader :title="__('Availability')" :subtitle="__('When people can book you')">
      <template #actions><WatchVideo video="availability" /></template>
    </PageHeader>

    <UiDataState
      :state="state"
      :label="__('Your schedule')"
      :forbidden-text="__('Your role cannot change availability. Ask a Scheduler admin in your workspace for access.')"
      data-testid="availability-state"
      @retry="load()"
    >
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('Availability')]) }}</UiVisuallyHidden>
        <div class="grid gap-6" aria-hidden="true" data-testid="availability-loading">
          <div class="grid gap-4 sm:grid-cols-3"><UiSkeleton v-for="i in 3" :key="i" :rows="1" height="h-9" :delay="1000" :announce="false" /></div>
          <div class="grid items-start gap-8 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <UiSkeleton :rows="7" height="h-12" :delay="1000" :announce="false" />
            <UiSkeleton :rows="1" height="h-40" :delay="1000" :announce="false" />
          </div>
        </div>
      </template>

      <template #forbidden>
        <div v-if="noHost" class="max-w-[30rem] py-2" data-testid="availability-forbidden">
          <h2 class="text-md font-semibold text-ink">{{ __('You do not take bookings with this account') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('Availability belongs to a host. To take bookings yourself, use Make me a host in Settings.') }}</p>
          <UiButton class="mt-4" :to="settingsTo('profile')" :label="__('Open Settings')" data-testid="availability-open-settings" />
        </div>
        <div v-else class="max-w-[30rem] py-2" data-testid="availability-forbidden">
          <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('Your role cannot change availability. Ask a Scheduler admin in your workspace for access.') }}</p>
          <UiButton class="mt-4" to="/" :label="__('Go to Dashboard')" />
        </div>
      </template>

      <div class="grid gap-6">
        <div class="flex flex-wrap items-end gap-4">
          <UiSelect
            v-if="showPicker"
            :model-value="current"
            :options="scheduleOptions"
            :label="__('Schedule')"
            class="w-full sm:w-60"
            data-testid="schedule-picker"
            @update:model-value="select(String($event ?? ''))"
          />
          <div class="w-full sm:w-60">
            <UiInput
              :model-value="form.title"
              :label="__('Schedule name')"
              maxlength="140"
              :error="titleError || undefined"
              data-testid="f-title"
              @update:model-value="onEdit('title', $event)"
            />
          </div>
          <div class="w-full sm:w-72">
            <UiCombobox
              :model-value="form.timezone"
              :options="zoneOptions(form.timezone)"
              :label="__('Time zone')"
              :clearable="false"
              data-testid="f-timezone"
              @update:model-value="(v) => v && onEdit('timezone', String(v))"
            />
          </div>
          <UiButton icon="lucide-plus" :label="__('New schedule')" data-testid="new-schedule" @click="newSchedule" />
        </div>
        <UiSwitch
          v-if="showDefault"
          :model-value="!!form.is_default"
          :label="__('Use as my default schedule')"
          data-testid="f-default"
          @update:model-value="onEdit('is_default', $event ? 1 : 0)"
        />

        <p v-if="presetNote" class="max-w-[45rem] rounded-control bg-sunk px-4 py-3 text-sm text-ink" data-state="empty" data-testid="first-run-note">
          {{ __('No schedule yet. We started you with weekday hours, 9 to 5, in your browser\'s time zone. Change anything, then save.') }}
        </p>

        <div class="grid items-start gap-8 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <UiPanel :title="__('Weekly hours')" data-testid="weekly-panel">
            <WeeklyHours :model-value="form.hours" :hour12="hour12" :week-start="weekStart" :error-day="errorDay" @update:model-value="onEdit('hours', $event)" />
            <p v-if="!hasHours" class="mt-4 flex items-start gap-2 text-sm text-ink" data-testid="no-hours">
              <span class="lucide-info mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>{{ __('Every day is off, so nobody can book you with this schedule.') }}
            </p>
            <template #footer>
              <div class="flex w-full flex-wrap items-center gap-x-4 gap-y-2">
                <UiButton variant="primary" :label="__('Save')" :loading="saving" data-testid="save-schedule" @click="save" />
                <p role="status" class="flex min-w-0 items-center text-sm">
                  <span v-if="dirty" class="inline-flex items-center gap-2 font-medium text-ink" data-testid="schedule-unsaved"
                    ><span class="size-2 shrink-0 rounded-full bg-warn" aria-hidden="true"></span>{{ __('Unsaved changes') }}</span
                  >
                  <span v-else-if="savedNote" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="schedule-saved"
                    ><span class="lucide-check size-4 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span
                  >
                </p>
                <UiButton v-if="canDelete" variant="danger" class="ms-auto" icon="lucide-trash-2" :label="__('Delete schedule')" data-testid="delete-schedule" @click="askDelete" />
              </div>
              <p v-if="saveError" role="alert" class="w-full text-sm font-medium text-danger" data-testid="save-error">{{ saveError }}</p>
            </template>
          </UiPanel>

          <UiPanel :title="__('Date overrides')" data-testid="overrides-panel">
            <p class="mb-4 text-sm text-ink-2">{{ __('Close a date or give it different hours. An override replaces your weekly hours on those days. Saved with the schedule.') }}</p>
            <DateOverrides
              :model-value="form.overrides"
              :hour12="hour12"
              :time-zone="form.timezone"
              :error-text="overrideError"
              @update:model-value="onEdit('overrides', $event)"
            />
          </UiPanel>
        </div>
      </div>
    </UiDataState>

    <UiAlertDialog
      :open="confirmDelete"
      :title="__('Delete {0}?', [savedOne?.title || form.title])"
      :description="__('Event types that use it switch to your default schedule.')"
      :cancel-label="__('Keep schedule')"
      :confirm-label="__('Delete schedule')"
      :loading="deleting"
      cancel-testid="delete-schedule-keep"
      confirm-testid="confirm-delete-schedule"
      data-testid="delete-schedule-dialog"
      @update:open="(v: boolean) => (confirmDelete = v)"
      @confirm="remove"
    >
      <p v-if="deleteError" role="alert" class="text-sm font-medium text-danger" data-testid="delete-schedule-error">{{ deleteError }}</p>
    </UiAlertDialog>
  </div>
</template>
