<script setup lang="ts">
// Workspace (admin; ux spec 44 section 6.13, plan 40 S-15): defaults for the whole site in one UiForm, one column.
// Panels: Booking pages (week start, time format, default zone), Defaults for new event types (notice, window), What
// invitees see (consent, privacy address, Powered by), Allowed websites (embedding), and (System Managers on demo
// sites only) Demo data, whose reset asks first through UiAlertDialog (section 9, row 13). The subtitle is the
// one-line admin note (ADM-06). "Save" at the end with "Saved" beside it (workspace-saved), no toast. Errors show by
// their field (UiForm), typed values stay. The server validates again; hosts get /forbidden from the router and 403
// from the API (the forbidden state). The six states go through UiDataState.
// Saved through frappe.client: the Scheduler Settings controller names every wrong field (sched_error data.fields).
// The activity log's days are the Scheduler Job row of Frappe's Log Settings, which only a System Manager may change.
import { computed, onMounted, ref, watch } from 'vue'
import { createDocumentResource, createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import {
  UiAlertDialog,
  UiButton,
  UiCheckbox,
  UiCombobox,
  UiDataState,
  UiField,
  UiForm,
  UiInput,
  UiPanel,
  UiRadioGroup,
  UiSelect,
  UiSkeleton,
  UiTextarea,
  UiVisuallyHidden,
  stateOf,
} from '@/components/ui'
import { __, plural } from '@/i18n'
import { ApiError, schedFetcher } from '@/api'
import { errorMessage } from '@/lib/errors'
import { toast } from '@/lib/toast'
import { zoneOptions } from '@/lib/zones'
import { isSystemManager, session } from '@/stores/session'

interface Form {
  default_timezone: string
  week_start: string
  time_format: '12 h' | '24 h'
  default_min_notice_minutes: string
  default_window_days: string
  privacy_policy_url: string
  consent_text: string
  embed_allowed_origins: string
  log_retention_days: string
}
const SETTINGS = 'Scheduler Settings'
const LOG_SETTINGS = 'Log Settings'
const JOB = 'Scheduler Job'
const DEFAULT_LOG_DAYS = 7

interface LogRow {
  name?: string
  ref_doctype: string
  days: number
}

const settingsDoc = createDocumentResource<Record<string, any>>({ doctype: SETTINGS, name: SETTINGS, auto: false })
const logDoc = createDocumentResource<{ logs_to_clear?: LogRow[] }>({ doctype: LOG_SETTINGS, name: LOG_SETTINGS, auto: false })
const logPermission = createResource<{ has_permission: boolean }>({ url: 'frappe.client.has_permission', method: 'GET' })
/** Log Settings is Frappe's, System Manager only: the activity log field shows only to someone who may change it. */
const canChangeLog = ref(false)

const DEFAULTS: Form = {
  default_timezone: 'UTC',
  week_start: 'Monday',
  time_format: '12 h',
  default_min_notice_minutes: '60',
  default_window_days: '30',
  privacy_policy_url: '',
  consent_text: '',
  embed_allowed_origins: '',
  log_retention_days: '7',
}

const loading = ref(true)
const loadError = ref<unknown>(null)
const form = ref<Form | null>(null)
const loaded = ref<Form | null>(null)
const errors = ref<Partial<Record<keyof Form, string>>>({})
const saveError = ref<unknown>(null)
const saving = ref(false)
const status = ref<'idle' | 'saved' | 'error'>('idle')
const state = computed(() => stateOf({ loading: loading.value, data: form.value, error: loadError.value }))

function normalise(r: Record<string, any> | null | undefined): Form {
  const x = r || {}
  const s = (v: unknown, d = '') => (typeof v === 'string' ? v : v == null ? d : String(v))
  return {
    default_timezone: s(x.default_timezone, DEFAULTS.default_timezone) || DEFAULTS.default_timezone,
    week_start: ['Monday', 'Sunday', 'Saturday'].includes(x.week_start) ? x.week_start : DEFAULTS.week_start,
    time_format: String(x.time_format || '').replace(/\s/g, '') === '24h' ? '24 h' : '12 h',
    default_min_notice_minutes: s(x.default_min_notice_minutes, DEFAULTS.default_min_notice_minutes),
    default_window_days: s(x.default_window_days, DEFAULTS.default_window_days),
    privacy_policy_url: s(x.privacy_policy_url) || s(x.privacy_url),
    consent_text: s(x.consent_text),
    embed_allowed_origins: s(x.embed_allowed_origins),
    log_retention_days: s(x.log_retention_days, DEFAULTS.log_retention_days),
  }
}

function getLogDays(rows: LogRow[] | undefined): number {
  return Number((rows || []).find((row) => row.ref_doctype === JOB)?.days) || DEFAULT_LOG_DAYS
}

async function loadLogDays(): Promise<number | null> {
  const permission = await logPermission.submit({ doctype: LOG_SETTINGS, docname: LOG_SETTINGS, perm_type: 'write' })
  canChangeLog.value = !!permission?.has_permission
  if (!canChangeLog.value) return null
  await logDoc.reload()
  return getLogDays(logDoc.doc?.logs_to_clear)
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const [, logDays] = await Promise.all([settingsDoc.reload(), loadLogDays()])
    form.value = normalise({ ...settingsDoc.doc, log_retention_days: logDays ?? DEFAULT_LOG_DAYS })
    loaded.value = { ...form.value }
    status.value = 'idle'
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
  }
}
onMounted(load)

const dirty = computed(() => !!form.value && !!loaded.value && (Object.keys(DEFAULTS) as (keyof Form)[]).some((k) => String(form.value![k]) !== String(loaded.value![k])))
watch(
  form,
  () => {
    if (status.value !== 'idle' && dirty.value) status.value = 'idle'
  },
  { deep: true },
)

const ORIGIN = /^https?:\/\/[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d{1,5})?$/i
const originLines = (t: string) => t.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)

function validate(f: Form): Partial<Record<keyof Form, string>> {
  const e: Partial<Record<keyof Form, string>> = {}
  if (!f.default_timezone) e.default_timezone = __('Choose a time zone.')
  if (!/^\d{1,6}$/.test(f.default_min_notice_minutes.trim())) e.default_min_notice_minutes = __('Enter a whole number of minutes, 0 or more.')
  if (!/^\d{1,4}$/.test(f.default_window_days.trim()) || Number(f.default_window_days) < 1) e.default_window_days = __('Enter a whole number of days, 1 or more.')
  const days = f.log_retention_days.trim()
  if (canChangeLog.value && (!/^\d{1,2}$/.test(days) || Number(days) < 1 || Number(days) > 90))
    e.log_retention_days = __('Enter a whole number of days from 1 to 90.')
  const url = f.privacy_policy_url.trim()
  if (url && !/^https:\/\/[^\s/]+\.[^\s/]+\S*$/i.test(url)) e.privacy_policy_url = __('Enter a full address starting with https://')
  const bad = originLines(f.embed_allowed_origins).find((o) => !ORIGIN.test(o))
  if (bad) e.embed_allowed_origins = __('{0} is not a website address. Use one per line, like https://example.com (no path).', [bad])
  return e
}
const fieldErrorCount = computed(() => Object.keys(errors.value).length)

async function save() {
  const f = form.value
  if (!f) return
  saveError.value = null
  errors.value = validate(f)
  if (fieldErrorCount.value) {
    status.value = 'error'
    return
  }
  saving.value = true
  try {
    await settingsDoc.setValue.submit({
      default_timezone: f.default_timezone,
      week_start: f.week_start,
      time_format: f.time_format,
      default_min_notice_minutes: Number(f.default_min_notice_minutes),
      default_window_days: Number(f.default_window_days),
      privacy_policy_url: f.privacy_policy_url.trim(),
      consent_text: f.consent_text.trim(),
      embed_allowed_origins: originLines(f.embed_allowed_origins).join('\n'),
    })
    const logDays = await saveLogDays(Number(f.log_retention_days))
    form.value = normalise({ ...settingsDoc.doc, log_retention_days: logDays ?? f.log_retention_days })
    loaded.value = { ...form.value }
    status.value = 'saved'
  } catch (e: any) {
    const fields = e instanceof ApiError ? e.data?.fields : null
    if (fields && typeof fields === 'object' && !Array.isArray(fields)) errors.value = Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, String(v)]))
    else saveError.value = e
    status.value = 'error'
  } finally {
    saving.value = false
  }
}

/** The Scheduler Job row of Log Settings; every other row goes back as it is. */
async function saveLogDays(days: number): Promise<number | null> {
  if (!canChangeLog.value) return null
  const rows = logDoc.doc?.logs_to_clear || []
  if (getLogDays(rows) === days && rows.some((row) => row.ref_doctype === JOB)) return days
  const kept = rows.map((row) => ({ name: row.name, ref_doctype: row.ref_doctype, days: row.ref_doctype === JOB ? days : row.days }))
  if (!kept.some((row) => row.ref_doctype === JOB)) kept.push({ name: undefined, ref_doctype: JOB, days })
  try {
    await logDoc.setValue.submit({ logs_to_clear: kept })
  } catch (e) {
    errors.value = { log_retention_days: errorMessage(e) }
    throw e
  }
  return getLogDays(logDoc.doc?.logs_to_clear)
}
const notSaved = computed(() =>
  fieldErrorCount.value || (saveError.value instanceof ApiError && saveError.value.data?.fields && Object.keys(saveError.value.data.fields).length)
    ? __('Not saved. Fix the fields marked above.')
    : __('Not saved. {0}', [errorMessage(saveError.value)]),
)
const summaryTitle = computed(() => plural(fieldErrorCount.value || 1, 'Not saved: {0} field needs a change', 'Not saved: {0} fields need a change'))

const formatOptions = computed(() => [
  { value: '12 h', label: __('12 hour') },
  { value: '24 h', label: __('24 hour') },
])
const weekOptions = computed(() => [
  { value: 'Monday', label: __('Monday') },
  { value: 'Saturday', label: __('Saturday') },
  { value: 'Sunday', label: __('Sunday') },
])
const zoneHelp = () =>
  __('For booking pages, emails to invitees, and hosts who have not chosen their own.') +
  ' ' +
  __('Decides what “today” is on the Dashboard, Bookings and Reports for a signed-in person who has no host profile. Hosts and invitees always use their own time zone.')
const set = <K extends keyof Form>(k: K, v: Form[K]) => form.value && (form.value = { ...form.value, [k]: v })

// Demo data panel: Benchpress staff only (a demo site and a System Manager, decided by the server's demo_allowed).
const showDemo = computed(() => session.demoAllowed && isSystemManager())
const confirmOpen = ref(false)
const withBranding = ref(false)
const resetting = ref(false)
const resetError = ref('')
function askReset() {
  resetError.value = ''
  confirmOpen.value = true
}
async function resetDemo() {
  resetting.value = true
  resetError.value = ''
  try {
    await schedFetcher({ url: 'benchpress_scheduler.demo.load.reset', method: 'POST', params: { with_branding: withBranding.value } })
    confirmOpen.value = false
    // Kept (ux spec 44 section 10, row 31): the reset changes data on other screens; nothing here shows it.
    toast.success(__('Demo data reset'))
    if (withBranding.value) window.setTimeout(() => window.location.reload(), 800)
    else load()
  } catch (e) {
    resetError.value = __('Could not reset. {0}', [errorMessage(e)])
  } finally {
    resetting.value = false
  }
}
</script>

<template>
  <div data-testid="page-workspace">
    <PageHeader :title="__('Workspace')" :subtitle="__('You set this up for the whole workspace. Hosts start from these defaults.')" />

    <UiDataState :state="state" :label="__('Workspace settings')" data-testid="workspace-state" @retry="load">
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('Workspace')]) }}</UiVisuallyHidden>
        <div class="grid max-w-[45rem] gap-6" aria-hidden="true">
          <UiSkeleton v-for="n in 4" :key="n" :rows="1" height="h-36" :delay="1000" :announce="false" />
        </div>
      </template>

      <UiForm
        v-if="form"
        :errors="errors"
        :server-error="saveError"
        :summary-title="summaryTitle"
        class="grid max-w-[45rem] gap-6"
        data-testid="workspace-form"
        @submit="save"
      >
        <UiPanel :title="__('Booking pages')">
          <div class="grid gap-5">
            <div class="grid gap-5 sm:grid-cols-2">
              <UiSelect
                :model-value="form.week_start"
                :options="weekOptions"
                :label="__('Week starts on')"
                :help="__('The first day of the week on booking pages, in weekly hours and in weekly booking limits.')"
                data-testid="f-week-start"
                @update:model-value="(v) => set('week_start', String(v))"
              />
              <UiRadioGroup
                :model-value="form.time_format"
                :options="formatOptions"
                :label="__('Time format')"
                orientation="horizontal"
                name="time_format"
                data-testid="f-time-format"
                @update:model-value="(v: string) => set('time_format', v as Form['time_format'])"
              />
            </div>
            <UiCombobox
              :model-value="form.default_timezone"
              :options="zoneOptions(form.default_timezone)"
              :label="__('Default time zone')"
              :clearable="false"
              :help="zoneHelp()"
              :error="errors.default_timezone"
              data-testid="f-timezone"
              @update:model-value="(v) => v && set('default_timezone', String(v))"
            />
          </div>
        </UiPanel>

        <UiPanel :title="__('Defaults for new event types')">
          <div class="grid gap-5 sm:grid-cols-2">
            <UiInput
              :model-value="form.default_min_notice_minutes"
              name="default_min_notice_minutes"
              :label="__('Minimum notice')"
              :suffix="__('min')"
              inputmode="numeric"
              class="tabular-nums"
              :help="__('How long before a start time people can still book.')"
              data-testid="f-notice"
              @update:model-value="set('default_min_notice_minutes', $event)"
            />
            <UiInput
              :model-value="form.default_window_days"
              name="default_window_days"
              :label="__('Booking window')"
              :suffix="__('days')"
              inputmode="numeric"
              class="tabular-nums"
              :help="__('How far ahead people can book.')"
              data-testid="f-window"
              @update:model-value="set('default_window_days', $event)"
            />
          </div>
        </UiPanel>

        <!-- Owner, 12 Dec 2026: the Activity log keeps 7 days by default. -->
        <UiPanel :title="__('Activity log')">
          <UiInput
            v-if="canChangeLog"
            :model-value="form.log_retention_days"
            name="log_retention_days"
            :label="__('Keep the activity log for')"
            :suffix="__('days')"
            inputmode="numeric"
            class="max-w-[16rem] tabular-nums"
            :help="__('From 1 to 90 days. Finished entries older than this are removed every day; entries still being sent or retried are kept.')"
            data-testid="f-log-days"
            @update:model-value="set('log_retention_days', $event)"
          />
          <p v-else class="text-sm text-ink-2" data-testid="log-days-staff-only">
            {{ __('Only a System Manager can change how long the activity log is kept.') }}
          </p>
        </UiPanel>

        <UiPanel :title="__('What invitees see')">
          <div class="grid gap-5">
            <UiTextarea
              :model-value="form!.consent_text"
              name="consent_text"
              :label="__('Consent text')"
              optional
              :rows="3"
              maxlength="500"
              :help="__('When filled in, invitees must tick a box with this text before they book.')"
              data-testid="f-consent"
              @update:model-value="set('consent_text', $event)"
            />
            <UiInput
              :model-value="form!.privacy_policy_url"
              name="privacy_policy_url"
              :label="__('Privacy policy address')"
              optional
              inputmode="url"
              autocapitalize="none"
              spellcheck="false"
              placeholder="https://example.com/privacy"
              :help="__('A small line at the bottom of booking pages.')"
              data-testid="f-privacy"
              @update:model-value="set('privacy_policy_url', $event)"
            />
          </div>
        </UiPanel>

        <!-- 47 host 8: a card title like its three siblings; the field under it is the address list. -->
        <UiPanel :title="__('Allowed websites')">
          <UiField :label="__('Website addresses')" name="embed_allowed_origins" testid="origins" :help="__('One website per line, like https://www.example.com.')">
            <p id="origins-help" class="text-sm text-ink-2" data-testid="origins-help">
              {{ __('Only these sites may show your booking page inside their own pages. Empty means no other site can.') }}
            </p>
            <UiTextarea
              :model-value="form!.embed_allowed_origins"
              :rows="3"
              spellcheck="false"
              autocapitalize="none"
              placeholder="https://www.example.com"
              class="font-mono"
              aria-describedby="origins-help"
              data-testid="f-origins"
              @update:model-value="set('embed_allowed_origins', $event)"
            />
          </UiField>
        </UiPanel>

        <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
          <UiButton type="submit" variant="primary" :label="__('Save')" :loading="saving" data-testid="save-workspace" />
          <p role="status" aria-live="polite" class="min-w-0 text-sm" data-testid="workspace-status">
            <span v-if="saving" class="sr-only">{{ __('Saving') }}</span>
            <span v-else-if="status === 'saved'" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="workspace-saved"
              ><span class="lucide-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span
            >
            <span v-else-if="status === 'error'" class="inline-flex items-start gap-1.5 font-medium text-danger" data-testid="workspace-not-saved"
              ><span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span>{{ notSaved }}</span
            >
            <span v-else-if="dirty" class="text-ink-2" data-testid="workspace-unsaved">{{ __('Unsaved changes') }}</span>
          </p>
        </div>

        <UiPanel v-if="showDemo" :title="__('Demo data')" :subtitle="__('Only on demo sites')" data-testid="demo-panel">
          <p class="text-sm text-ink-2">{{ __('Remove the invented demo hosts, event types and bookings and load them again. Real data is not touched.') }}</p>
          <div class="mt-4"><UiButton variant="danger" icon="lucide-rotate-ccw" :label="__('Reset demo data')" data-testid="demo-reset" @click="askReset" /></div>
        </UiPanel>
      </UiForm>
    </UiDataState>

    <UiAlertDialog
      v-model:open="confirmOpen"
      :title="__('Reset demo data?')"
      :description="__('The invented demo hosts, event types and bookings are removed and loaded again. Real data and demo sign-ins stay.')"
      :confirm-label="__('Reset demo data')"
      :cancel-label="__('Keep current data')"
      :loading="resetting"
      confirm-testid="demo-confirm"
      cancel-testid="demo-keep"
      data-testid="demo-dialog"
      @confirm="resetDemo"
    >
      <UiCheckbox v-model="withBranding" :label="__('Also reset the branding to the demo brand')" data-testid="demo-with-branding" />
      <p v-if="resetError" role="alert" class="mt-3 text-sm font-medium text-danger" data-testid="demo-error">{{ resetError }}</p>
    </UiAlertDialog>
  </div>
</template>
