<script setup lang="ts">
// Event type editor (plan 40 S-04; 44-ux-spec.md section 6.2). Six tabs on one form (UiTabs, every panel kept mounted),
// "How invitees see it" beside the form from 1366 px (under it below, folded behind "Show preview" below 768 px), and
// a save bar sticky at the bottom of the content column: "Unsaved changes" or "Saved" at the inline start, Save
// ("Create" while new) at the end. The page sets scroll-padding-bottom to the bar's height plus 16 px, so a focused
// field is never under it (WCAG 2.4.11).
// A template (?template=id) only fills the form; nothing is saved until Create. `?tab=` selects the tab.
// After Create the URL becomes /event-types/<name> and the share panel shows the link with Copy and Preview without
// leaving the page (REQ UX-04). No toast for a save: the bar and the panel show the result (ux spec section 10).
// Errors (STD-05): checked on Save, then a field is checked again when it is left, never while typing. Each message
// sits under its field, tied with aria-describedby by the kit, and what was typed stays. With more than three wrong
// fields a summary above the form takes focus, one line per field that moves focus to it (switching tab first);
// with one to three, focus moves to the first wrong field. A refusal from the server for a field shows under that
// field until it is edited; one for no field shows "Not saved. {0}" under the bar.
// The five states plus ready go through UiDataState: loading (nothing for a second, then the editor's outline),
// error (or "Event type not found"), forbidden (403), offline, ready. Leaving with unsaved changes asks through
// UiAlertDialog (ux spec section 9, row 14).
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import { UiAlertDialog, UiButton, UiCollapsible, UiDataState, UiLink, UiTabs, UiTooltip, type UiDataStatus, type UiTab } from '@/components/ui'
import DetailsTab, { type TeamLite } from '@/components/host/eventtype/DetailsTab.vue'
import LimitsTab from '@/components/host/eventtype/LimitsTab.vue'
import LocationTab, { type LocationOption } from '@/components/host/eventtype/LocationTab.vue'
import QuestionEditor from '@/components/host/eventtype/QuestionEditor.vue'
import TeamTab, { type PickerHost } from '@/components/host/eventtype/TeamTab.vue'
import ShareTab from '@/components/host/eventtype/ShareTab.vue'
import SharePanel from '@/components/host/eventtype/SharePanel.vue'
import PreviewCard from '@/components/host/eventtype/PreviewCard.vue'
import {
  blankForm,
  fieldLabel,
  fieldTestid,
  fromServer,
  ownableTeams,
  previewPath,
  serverFieldErrors,
  tabOf,
  toPayload,
  validate,
  withoutOwner,
  TEAM_KINDS,
  type EventTypeForm,
  type FieldErrors,
  type TabKey,
  teamHostsFor,
} from '@/components/host/eventtype/model'
import { findTemplate } from '@/lib/templates'
import { __ } from '@/i18n'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { getMyHost } from '@/lib/myHost'
import { connection } from '@/stores/ui'
import { loadSetup } from '@/stores/setup'

const EVENT_TYPE = 'Scheduler Event Type'
const scheduleList = createResource<{ name: string; title?: string }[]>({ url: 'frappe.client.get_list', method: 'GET' })
const hostList = createResource<PickerHost[]>({ url: 'frappe.client.get_list', method: 'GET' })
const teamDoc = createResource<{ members?: { host: string }[] }>({ url: 'frappe.client.get', method: 'GET' })
const insertDoc = createResource<{ name: string }>({ url: 'frappe.client.insert' })
const setValue = createResource<{ name: string }>({ url: 'frappe.client.set_value' })

const route = useRoute()
const router = useRouter()

const form = reactive<EventTypeForm>(blankForm())
const snapshot = ref(JSON.stringify(form))
const errors = ref<FieldErrors>({})
const attempted = ref(false)
const loading = ref(true)
const loadError = ref<unknown>(null)
const saving = ref(false)
const notice = ref('')
const savedNote = ref(false)
const saveProblem = ref('')
const created = ref<{ title: string; url: string } | null>(null)

const teams = ref<TeamLite[]>([])
const schedules = ref<{ value: string; label: string }[]>([])
const locationOptions = ref<LocationOption[]>([])
const locationError = ref(false)
const pickable = ref<PickerHost[]>([])
const ruleText = ref('')
const ruleTexts = ref<Record<string, string>>({})

const editName = computed(() => (route.params.name ? String(route.params.name) : ''))
const isNew = computed(() => !form.name)
const dirty = computed(() => JSON.stringify(form) !== snapshot.value)
const isTeam = computed(() => form.owner_kind === 'Team')

function setForm(next: EventTypeForm, markClean = true) {
  Object.assign(form, next)
  if (markClean) snapshot.value = JSON.stringify(form)
}

// ---- tabs ----
const TAB_KEYS: TabKey[] = ['details', 'limits', 'location', 'questions', 'team', 'share']
const tab = ref<TabKey>('details')
function readTab() {
  const t = String(route.query.tab || '')
  tab.value = (TAB_KEYS as string[]).includes(t) ? (t as TabKey) : 'details'
}
function setTab(v: string) {
  tab.value = v as TabKey
  router.replace({ query: { ...route.query, tab: v === 'details' ? undefined : v } })
}
const tabErrors = computed(() => {
  const s = new Set<TabKey>()
  for (const k of Object.keys(errors.value)) s.add(tabOf(k))
  return s
})
const tabs = computed<UiTab[]>(() => [
  { value: 'details', label: __('Details'), error: tabErrors.value.has('details') },
  { value: 'limits', label: __('Availability and limits'), error: tabErrors.value.has('limits') },
  { value: 'location', label: __('Location'), error: tabErrors.value.has('location') },
  { value: 'questions', label: __('Questions'), count: form.questions.length || undefined, error: tabErrors.value.has('questions') },
  { value: 'team', label: __('Team'), hidden: !isTeam.value, error: tabErrors.value.has('team') },
  { value: 'share', label: __('Share'), disabled: isNew.value, disabledReason: __('Save first'), error: false },
])
watch(isTeam, (t) => {
  if (!t && tab.value === 'team') setTab('details')
})

// ---- loading ----
const slow = ref(false)
let slowTimer: number | undefined
onBeforeUnmount(() => window.clearTimeout(slowTimer))

async function loadSupport() {
  const [t, s, l] = await Promise.allSettled([
    api.get<TeamLite[]>('host.list_teams'),
    scheduleList.fetch({ doctype: 'Scheduler Schedule', fields: ['name', 'title'], order_by: 'is_default desc, creation asc', limit_page_length: 100 }),
    api.get<LocationOption[]>('integrations.get_location_options'),
  ])
  teams.value = t.status === 'fulfilled' && Array.isArray(t.value) ? t.value : []
  schedules.value = s.status === 'fulfilled' && Array.isArray(s.value) ? s.value.map((x) => ({ value: x.name, label: x.title || x.name })) : []
  locationError.value = l.status === 'rejected'
  locationOptions.value = l.status === 'fulfilled' && Array.isArray(l.value) ? l.value : []
}

/** Only the team's own active members can be hosts of a team event type (at most 200, the team's limit). */
async function loadTeamHosts() {
  pickable.value = []
  if (!isTeam.value || !form.team) return
  try {
    const team = await teamDoc.fetch({ doctype: 'Scheduler Team', name: form.team })
    const members = (team?.members || []).map((m) => m.host)
    if (!members.length) return
    const hosts = await hostList.fetch({
      doctype: 'Scheduler Host',
      fields: ['name', 'display_name', 'photo'],
      filters: { name: ['in', members], is_active: 1 },
      order_by: 'display_name asc',
      limit_page_length: members.length,
    })
    // In the team's own order (the admin's order on the team), not by name.
    const rows: PickerHost[] = Array.isArray(hosts) ? hosts : []
    pickable.value = [...rows].sort((a, b) => members.indexOf(a.name) - members.indexOf(b.name))
    prefillTeamHosts()
  } catch {
    pickable.value = []
  }
}

/**
 * A new team event type starts with every active member of the team as a host, so the manager does not add again the
 * people the admin already put in the team: rotating hosts (all included for Collective), Round robin as the method.
 * The Team tab is then only for exceptions. Hosts the manager already chose for this team are kept; hosts of another
 * team (after a change of owner) are replaced, since only the owner team's members can be hosts.
 */
function prefillTeamHosts() {
  if (!isNew.value) return
  const rows = teamHostsFor(form.hosts, pickable.value, form.kind)
  if (rows) form.hosts.splice(0, form.hosts.length, ...rows)
}

async function loadRule() {
  ruleText.value = ''
  if (!isTeam.value || !form.team) return
  try {
    const r = await api.get<{ rule_text?: string; rule_texts?: Record<string, string> }>('host.get_team_counts', { name: form.team, days: 30 })
    ruleText.value = r?.rule_text || ''
    ruleTexts.value = r?.rule_texts && typeof r.rule_texts === 'object' ? r.rule_texts : {}
  } catch {
    ruleText.value = ''
  }
}

async function load() {
  loading.value = true
  loadError.value = null
  errors.value = {}
  serverErrors = {}
  attempted.value = false
  notice.value = ''
  savedNote.value = false
  saveProblem.value = ''
  created.value = null
  window.clearTimeout(slowTimer)
  slow.value = false
  slowTimer = window.setTimeout(() => (slow.value = true), 1000)
  loadSetup()
  try {
    const support = loadSupport()
    if (editName.value) {
      const rec = await api.get<Record<string, any>>('host.get_event_type', { name: editName.value })
      await support
      setForm(fromServer(rec))
    } else {
      await support
      const base = blankForm()
      base.slug_auto = true // derived from the title until the host edits the link field (model.ts sendsSlug)
      try {
        const d = await api.get<{ min_notice_minutes?: number; window_days?: number }>('host.get_event_defaults')
        if (Number.isFinite(Number(d?.min_notice_minutes))) base.min_notice_minutes = Number(d.min_notice_minutes)
        if (Number.isFinite(Number(d?.window_days))) base.window_days = Number(d.window_days)
      } catch {
        /* keep the built-in 60 and 30 */
      }
      const tpl = findTemplate(String(route.query.template || ''))
      if (tpl) {
        const f = { ...base, ...JSON.parse(JSON.stringify(tpl.form)) } as EventTypeForm
        if (tpl.needsTeam) {
          const own = ownableTeams(teams.value)
          if (own.length) {
            f.owner_kind = 'Team'
            f.team = own[0].name
          } else {
            f.owner_kind = 'Host'
            f.kind = 'One-on-one'
            notice.value = teams.value.length
              ? __('This template is for a team. Only a team manager or an admin can make team event types, so it starts as one-on-one.')
              : __('This template is for a team. You are not in a team yet, so it starts as one-on-one.')
          }
        } else {
          f.owner_kind = 'Host'
        }
        setForm(f)
      } else {
        setForm(base)
      }
    }
    readTab()
    if (isNew.value && tab.value === 'share') tab.value = 'details'
    await loadRule()
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
    window.clearTimeout(slowTimer)
  }
}
onMounted(load)
watch(editName, (n, o) => {
  // Moving from "new" to the saved record keeps the form (save() sets it); any other change reloads.
  if (n && n === form.name) return
  if (n !== o) load()
})
watch(() => [form.team, form.kind], loadRule)
watch(() => [form.team, isTeam.value], loadTeamHosts)
watch(() => route.query.tab, readTab)
watch(dirty, (d) => {
  if (d) {
    savedNote.value = false
    saveProblem.value = ''
  }
})

// ---- states ----
const loadCode = computed(() => {
  const e = loadError.value as { status?: number; code?: string | null; name?: string } | null
  return e
})
const notFound = computed(() => loadCode.value?.code === 'NOT_FOUND' || loadCode.value?.status === 404)
const state = computed<UiDataStatus>(() => {
  if (loading.value) return 'loading'
  const e = loadCode.value
  if (!e) return 'ready'
  if (e.status === 403) return 'forbidden'
  if (!notFound.value && (connection.offline || e.name === 'TypeError' || [0, 502, 503, 504].includes(Number(e.status)))) return 'offline'
  return 'error'
})
const errorDetail = computed(() => (loadCode.value?.code && !notFound.value ? errorMessage(loadCode.value) : ''))

// ---- errors shown beside fields ----
// What the server refused, kept until that field's value changes.
let serverErrors: Record<string, { message: string; value: string }> = {}
function valueOf(key: string): string {
  let v: any = form
  for (const part of key.split('.')) v = v == null ? v : v[part]
  return JSON.stringify(v ?? null)
}
function currentErrors(): FieldErrors {
  const out: FieldErrors = { ...validate(form) }
  for (const [k, s] of Object.entries(serverErrors)) {
    if (valueOf(k) === s.value) out[k] ??= s.message
    else delete serverErrors[k]
  }
  return out
}
// After a failed Save, a field is checked again when it is left (never while typing).
function onFieldLeft() {
  if (!attempted.value) return
  window.setTimeout(() => (errors.value = currentErrors()), 0)
}

const formEl = ref<HTMLElement | null>(null)
const summaryEl = ref<HTMLElement | null>(null)
function elementFor(key: string): HTMLElement | null {
  const root = formEl.value
  if (!root) return null
  const el = root.querySelector<HTMLElement>(`[data-testid="${fieldTestid(key)}"]`) || (key === 'duration_minutes' ? root.querySelector<HTMLElement>('[data-testid="f-duration"]') : null)
  if (!el) return null
  if (el.matches('input, textarea, button, [tabindex]')) return el
  return el.querySelector<HTMLElement>('[role=radio][data-state=checked], input, textarea, button, [role=radio]')
}
/** Errors in page order: by tab, then by where the field sits in its tab. */
function ordered(keys: string[]): string[] {
  return [...keys].sort((a, b) => {
    const ta = TAB_KEYS.indexOf(tabOf(a))
    const tb = TAB_KEYS.indexOf(tabOf(b))
    if (ta !== tb) return ta - tb
    const ea = elementFor(a)
    const eb = elementFor(b)
    if (!ea || !eb) return 0
    return ea.compareDocumentPosition(eb) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1
  })
}
const summaryItems = computed(() => ordered(Object.keys(errors.value)).map((k) => ({ key: k, label: fieldLabel(k), message: errors.value[k] })))
const summaryTitle = computed(() => __('Not saved: {0} fields need a change', [summaryItems.value.length]))
const summaryShown = computed(() => attempted.value && summaryItems.value.length > 3)

async function focusField(key: string) {
  const t = tabOf(key)
  if (tab.value !== t) setTab(t)
  await nextTick()
  const el = elementFor(key)
  el?.focus()
  el?.scrollIntoView({ block: 'center' })
}
async function reveal() {
  const keys = ordered(Object.keys(errors.value))
  if (!keys.length) return
  if (keys.length > 3) {
    // Show the first wrong tab behind the summary, so the first line leads somewhere visible.
    const t = tabOf(keys[0])
    if (tab.value !== t) setTab(t)
    await nextTick()
    summaryEl.value?.focus()
    summaryEl.value?.scrollIntoView({ block: 'start' })
  } else await focusField(keys[0])
}

// ---- save ----
async function save() {
  if (saving.value) return
  attempted.value = true
  saveProblem.value = ''
  errors.value = currentErrors()
  if (Object.keys(errors.value).length) {
    await reveal()
    return
  }
  saving.value = true
  const creating = isNew.value
  try {
    const payload = toPayload(form)
    const written = creating
      ? await insertDoc.submit({ doc: { ...payload, doctype: EVENT_TYPE, ...(payload.owner_kind === 'Host' ? { host: await getMyHost() } : {}) } })
      : await setValue.submit({ doctype: EVENT_TYPE, name: form.name, fieldname: withoutOwner(payload) })
    const rec = await api.get<Record<string, any>>('host.get_event_type', { name: written?.name || form.name })
    const saved = fromServer(rec)
    setForm(saved)
    errors.value = {}
    serverErrors = {}
    attempted.value = false
    if (creating && saved.name) {
      created.value = { title: saved.title || form.title, url: saved.url }
      guardOff = true
      await router.replace({ path: '/event-types/' + encodeURIComponent(saved.name), query: route.query.tab ? { tab: String(route.query.tab) } : {} })
      guardOff = false
      window.scrollTo({ top: 0 })
    } else savedNote.value = true
  } catch (e) {
    const fe = serverFieldErrors(e)
    if (Object.keys(fe).length) {
      for (const [k, m] of Object.entries(fe)) serverErrors[k] = { message: m, value: valueOf(k) }
      errors.value = currentErrors()
      await reveal()
    } else if (connection.offline || (e as { name?: string })?.name === 'TypeError') {
      saveProblem.value = __('You are offline. Your changes are kept on this page; save when you are back online.')
    } else {
      saveProblem.value = __('Not saved. {0}', [errorMessage(e)])
    }
  } finally {
    saving.value = false
  }
}

const preview = () => window.open(previewPath(form.url), '_blank', 'noopener')

// ---- unsaved-changes guard ----
let guardOff = false
const leaveOpen = ref(false)
let leaveResolve: ((ok: boolean) => void) | null = null
function askLeave(): Promise<boolean> {
  leaveOpen.value = true
  return new Promise((resolve) => (leaveResolve = resolve))
}
function answerLeave(ok: boolean) {
  leaveOpen.value = false
  leaveResolve?.(ok)
  leaveResolve = null
}
onBeforeRouteLeave(() => {
  if (guardOff || !dirty.value) return true
  return askLeave()
})
function beforeUnload(e: BeforeUnloadEvent) {
  if (dirty.value) {
    e.preventDefault()
    e.returnValue = ''
  }
}

// ---- layout ----
// scroll-padding covers most focus moves, but a browser leaves a field that is already partly in view where it is.
// So a focused field that sits under the save bar (or under the sticky header) is scrolled clear, 16 px from both.
const barEl = ref<HTMLElement | null>(null)
function keepClear(e: FocusEvent) {
  const el = e.target as HTMLElement | null
  const bar = barEl.value
  if (!el || !bar || el.getAttribute('role') === 'tabpanel') return
  const r = el.getBoundingClientRect()
  const barTop = bar.getBoundingClientRect().top
  const headerBottom = document.querySelector('header')?.getBoundingClientRect().bottom ?? 0
  if (r.height > barTop - headerBottom - 32) return
  if (r.bottom > barTop - 16) window.scrollBy({ top: r.bottom - barTop + 16 })
  else if (r.top < headerBottom + 16) window.scrollBy({ top: r.top - headerBottom - 16 })
}
// The save bar is 64 px (72 px under a coarse pointer); the page keeps a focused field 16 px clear of it.
const narrow = ref(false)
let narrowQuery: MediaQueryList | null = null
const onNarrow = () => (narrow.value = !!narrowQuery?.matches)
onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload)
  document.documentElement.style.scrollPaddingBottom = '5.5rem'
  // matchMedia is missing in some test DOMs: without it the preview stays open (the wide layout).
  narrowQuery = typeof window.matchMedia === 'function' ? window.matchMedia('(max-width: 767px)') : null
  onNarrow()
  narrowQuery?.addEventListener('change', onNarrow)
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', beforeUnload)
  document.documentElement.style.scrollPaddingBottom = ''
  narrowQuery?.removeEventListener('change', onNarrow)
})

const pageTitle = computed(() => (isNew.value ? __('New event type') : form.title || __('Event type')))
const showTeamHint = computed(() => isTeam.value && TEAM_KINDS.includes(form.kind) && !form.hosts.length)
const leaveText = computed(() => __('Your changes to {0} are lost.', [form.title.trim() || __('this event type')]))
</script>

<template>
  <UiDataState :state="state">
    <template #loading>
      <div aria-busy="true" data-testid="editor-loading">
        <span class="sr-only">{{ __('Loading {0}', [__('Event type')]) }}</span>
        <div v-if="slow" aria-hidden="true">
          <div class="mb-6 h-7 w-64 max-w-full rounded-control bg-sunk"></div>
          <div class="grid gap-8 min-[1366px]:grid-cols-[minmax(0,45rem)_minmax(0,20rem)]">
            <div>
              <div class="mb-6 flex gap-4 border-b border-line pb-3">
                <div v-for="i in 5" :key="i" class="h-5 w-20 rounded-control bg-sunk"></div>
              </div>
              <div v-for="i in 6" :key="i" class="mb-6">
                <div class="mb-2 h-4 w-32 rounded-control bg-sunk"></div>
                <div class="h-9 w-full rounded-control border border-line bg-paper-2"></div>
              </div>
            </div>
            <div class="hidden h-80 rounded-surface border border-line bg-paper-2 min-[1366px]:block"></div>
          </div>
        </div>
      </div>
    </template>

    <template #error>
      <PageHeader :title="__('Event type')" :back="{ label: __('Event types'), to: '/event-types', testid: 'back' }" />
      <div v-if="notFound" class="max-w-[30rem]" data-testid="editor-not-found">
        <h2 class="text-md font-semibold text-ink">{{ __('Event type not found') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('It may have been deleted. Your other event types are on the list.') }}</p>
        <UiButton class="mt-4" variant="secondary" to="/event-types" :label="__('Event types')" />
      </div>
      <div v-else role="alert" class="max-w-[30rem]" data-testid="editor-error">
        <h2 class="text-md font-semibold text-ink">{{ __('This event type did not load') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
        <p v-if="errorDetail" class="mt-1 text-sm text-ink-2">{{ errorDetail }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="editor-retry" @click="load" />
      </div>
    </template>

    <template #forbidden>
      <PageHeader :title="__('Event type')" :back="{ label: __('Event types'), to: '/event-types', testid: 'back' }" />
      <div class="max-w-[30rem]" data-testid="editor-forbidden">
        <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('This event type belongs to someone else, so you cannot edit it. Ask a Scheduler admin in your workspace for access.') }}</p>
        <UiButton class="mt-4" variant="secondary" to="/" :label="__('Go to Dashboard')" />
      </div>
    </template>

    <template #offline>
      <PageHeader :title="__('Event type')" :back="{ label: __('Event types'), to: '/event-types', testid: 'back' }" />
      <div class="max-w-[30rem]" data-testid="editor-offline">
        <h2 class="text-md font-semibold text-ink">{{ __('You are offline') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('This page needs a connection to load. It loads when you are back online.') }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="editor-retry" @click="load" />
      </div>
    </template>

    <div data-testid="editor-head">
      <PageHeader :title="pageTitle" :back="{ label: __('Event types'), to: '/event-types', testid: 'back' }">
        <template #actions>
          <WatchVideo :videos="isTeam ? ['round-robin', 'create-event-type', 'share-and-embed'] : ['create-event-type', 'round-robin', 'share-and-embed']" />
          <UiTooltip :text="__('Save first')" :disabled="!isNew">
            <UiButton
              variant="secondary"
              icon="lucide-external-link"
              :label="__('Preview')"
              :aria-disabled="isNew ? 'true' : undefined"
              :class="isNew ? 'cursor-not-allowed opacity-60' : ''"
              data-testid="preview"
              @click="!isNew && preview()"
            />
          </UiTooltip>
        </template>
      </PageHeader>
    </div>

    <SharePanel v-if="created && form.url" :title="created.title" :url="form.url" @hide="created = null" />

    <p v-if="notice" class="mb-6 rounded-control bg-sunk px-4 py-3 text-sm text-ink" role="status" data-testid="template-notice">{{ notice }}</p>
    <p v-if="showTeamHint" class="mb-6 text-sm text-ink-2" role="status">{{ __('Add the hosts on the Team tab before you share this link.') }}</p>

    <div
      v-if="summaryShown"
      ref="summaryEl"
      tabindex="-1"
      class="mb-6 rounded-control bg-danger-soft p-4 text-sm text-ink focus:outline-none focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
      aria-labelledby="et-summary-title"
      data-testid="editor-summary"
    >
      <div role="alert">
        <h2 id="et-summary-title" class="font-semibold text-danger">{{ summaryTitle }}</h2>
        <ul class="mt-2 flex flex-col gap-1">
          <li v-for="item in summaryItems" :key="item.key">
            <UiLink as="button" type="button" tone="ink" standalone class="text-start" :data-testid="'summary-' + item.key" @click="focusField(item.key)">{{
              __('{0}: {1}', [item.label, item.message])
            }}</UiLink>
          </li>
        </ul>
      </div>
    </div>

    <div class="grid gap-8 min-[1366px]:grid-cols-[minmax(0,45rem)_minmax(0,20rem)]">
      <!-- Below 768 px the six tabs wrap to a second line instead of scrolling out of sight (47-finish-review host 7):
           every section stays visible, Share included. Only this editor's own tab list (a child of UiTabs' root). -->
      <div ref="formEl" class="min-w-0 max-md:[&>div>[role=tablist]]:flex-wrap" data-testid="editor-form" @focusout="onFieldLeft" @focusin="keepClear">
        <UiTabs :model-value="tab" :tabs="tabs" :ariaLabel="__('Event type sections')" keep-alive @update:model-value="setTab">
          <template #tab-details>
            <div class="max-w-[45rem] pt-6" data-tab="details"><DetailsTab :form="form" :errors="errors" :teams="teams" :is-new="isNew" /></div>
          </template>
          <template #tab-limits>
            <div class="max-w-[45rem] pt-6" data-tab="limits"><LimitsTab :form="form" :errors="errors" :schedules="schedules" /></div>
          </template>
          <template #tab-location>
            <div class="max-w-[45rem] pt-6" data-tab="location"><LocationTab :form="form" :errors="errors" :options="locationOptions" :options-error="locationError" /></div>
          </template>
          <template #tab-questions>
            <div class="max-w-[45rem] pt-6" data-tab="questions"><QuestionEditor :form="form" :errors="errors" /></div>
          </template>
          <template #tab-team>
            <div class="max-w-[45rem] pt-6" data-tab="team"><TeamTab :form="form" :errors="errors" :pickable="pickable" :rule-text="ruleText" :rule-texts="ruleTexts" /></div>
          </template>
          <template #tab-share>
            <div class="max-w-[45rem] pt-6" data-tab="share"><ShareTab v-if="!isNew" :form="form" /></div>
          </template>
        </UiTabs>
      </div>

      <aside :aria-label="__('How invitees see it')" class="min-w-0 max-[1365px]:max-w-[24rem]">
        <UiCollapsible v-if="narrow" :label="__('Show preview')" variant="row" data-testid="preview-toggle"><PreviewCard :form="form" class="mt-3" /></UiCollapsible>
        <div v-else class="min-[1366px]:sticky min-[1366px]:top-20"><PreviewCard :form="form" /></div>
      </aside>
    </div>

    <div ref="barEl" class="sticky bottom-0 z-sticky -mx-4 mt-8 border-t border-line bg-paper-2 px-4 md:-mx-6 md:px-6 lg:-mx-8 lg:px-8" data-testid="save-bar">
      <div class="flex min-h-16 items-center justify-between gap-4 [@media(pointer:coarse)]:min-h-[4.5rem]">
        <p role="status" class="flex min-w-0 items-center gap-2 text-sm">
          <span v-if="dirty" class="inline-flex items-center gap-2 font-medium text-ink" data-testid="unsaved"><span class="size-2 shrink-0 rounded-full bg-warn" aria-hidden="true"></span>{{ __('Unsaved changes') }}</span>
          <span v-else-if="savedNote" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="editor-saved"><span class="lucide-check size-4 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span>
        </p>
        <UiButton :variant="created && !dirty ? 'secondary' : 'primary'" :label="isNew ? __('Create') : __('Save')" :loading="saving" data-testid="save" @click="save" />
      </div>
      <p v-if="saveProblem" role="alert" class="pb-3 text-sm font-medium text-danger" data-testid="save-error">{{ saveProblem }}</p>
      <p v-else-if="connection.offline" role="status" class="pb-3 text-sm text-ink-2" data-testid="save-offline">
        {{ __('You are offline. Your changes are kept on this page; save when you are back online.') }}
      </p>
    </div>
  </UiDataState>

  <UiAlertDialog
    :open="leaveOpen"
    :title="__('Leave without saving?')"
    :description="leaveText"
    :confirm-label="__('Leave without saving')"
    :cancel-label="__('Keep editing')"
    confirm-testid="leave-confirm"
    cancel-testid="leave-keep"
    data-testid="leave-dialog"
    @confirm="answerLeave(true)"
    @cancel="answerLeave(false)"
  />
</template>
