<script setup lang="ts">
// Event types list (plan 40 S-03; 44-ux-spec.md section 6.1): cards in a grid of columns at least 320 px wide, each
// with its colour dot, title, length and kind, path, the on/off switch, "Copy link" and a menu (Edit, Duplicate,
// Preview, Delete). "New event type" is a menu: Blank or a template. Nothing is created until the editor's Create.
// A team lead or an admin picks Mine, Team or All. The six states go through UiDataState: loading (nothing for a
// second, then three card outlines), empty (the same menu as "New event type"), error with Try again, forbidden (403),
// offline (never loaded while offline), ready.
// Asking first (ux spec section 9): Delete (row 1) and switching off a type that still has bookings to come (row 2)
// go through UiAlertDialog with focus on the safe button. Switching on, or off with nothing to come, acts at once and
// the kept toast says what it means for the link (section 10, row 21). Duplicate keeps its toast (row 22).
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import { UiAlertDialog, UiButton, UiDataState, UiMenu, UiTabs, type UiDataStatus, type UiMenuGroup } from '@/components/ui'
import EventTypeCard, { type EventTypeRowData } from '@/components/host/eventtype/EventTypeCard.vue'
import { previewPath } from '@/components/host/eventtype/model'
import { eventTemplates } from '@/lib/templates'
import { __, plural } from '@/i18n'
import { api, getDocumentCopy } from '@/api'
import { errorMessage } from '@/lib/errors'
import { toast } from '@/lib/toast'
import { session } from '@/stores/session'
import { connection } from '@/stores/ui'

const EVENT_TYPE = 'Scheduler Event Type'
// The copy keeps everything but its name, its link and whether it is on; the server makes a free link from the title.
const NOT_COPIED = ['name', 'route_key', 'rr_last_host', 'owner', 'creation', 'modified', 'modified_by', 'docstatus', 'idx']

const setValue = createResource({ url: 'frappe.client.set_value' })
const insertDoc = createResource<{ name: string; title: string }>({ url: 'frappe.client.insert' })
const deleteDoc = createResource({ url: 'frappe.client.delete' })
const router = useRouter()
const rows = ref<EventTypeRowData[]>([])
const loaded = ref(false)
const loading = ref(true)
const error = ref<unknown>(null)
const hasTeams = ref(false)
const scope = ref<'mine' | 'team' | 'all'>(session.isAdmin ? 'all' : 'mine')
const busy = ref<string | null>(null)

// Loading shows nothing for the first second, then the skeleton (44-ux-spec.md section 6.0).
const slow = ref(false)
let slowTimer: number | undefined
function startSlowTimer() {
  window.clearTimeout(slowTimer)
  slow.value = false
  slowTimer = window.setTimeout(() => (slow.value = true), 1000)
}
onBeforeUnmount(() => window.clearTimeout(slowTimer))

let seq = 0
async function load() {
  const my = ++seq
  loading.value = true
  error.value = null
  if (!loaded.value) startSlowTimer()
  try {
    const data = await api.get<EventTypeRowData[]>('host.list_event_types', { scope: scope.value })
    if (my === seq) {
      rows.value = Array.isArray(data) ? data : []
      loaded.value = true
    }
  } catch (e) {
    if (my === seq) error.value = e
  } finally {
    if (my === seq) loading.value = false
  }
}
onMounted(async () => {
  load()
  try {
    const teams = await api.get<unknown[]>('host.list_teams')
    hasTeams.value = Array.isArray(teams) && teams.length > 0
  } catch {
    hasTeams.value = false
  }
})
watch(scope, () => {
  loaded.value = false
  rows.value = []
  load()
})

// 403 is forbidden; no answer, 502, 503, 504 or the offline flag is offline; anything else is an error (31 §2.5.6).
function failedState(e: unknown): UiDataStatus {
  const err = e as { status?: number; name?: string } | null
  if (err?.status === 403) return 'forbidden'
  if (connection.offline || err?.name === 'TypeError' || [0, 502, 503, 504].includes(Number(err?.status))) return 'offline'
  return 'error'
}
const state = computed<UiDataStatus>(() => {
  if (loaded.value) return rows.value.length ? 'ready' : 'empty'
  if (error.value) return failedState(error.value)
  return 'loading'
})
const errorDetail = computed(() => {
  const e = error.value as { code?: string | null } | null
  return e?.code ? errorMessage(e) : ''
})

const scopeTabs = computed(() => [
  { value: 'mine', label: __('Mine') },
  { value: 'team', label: __('Team') },
  ...(session.isAdmin ? [{ value: 'all', label: __('All') }] : []),
])
const showScope = computed(() => session.isAdmin || hasTeams.value)
// The slots the list body fills: one panel per scope tab, or the plain div's default slot.
const listSlots = computed(() => (showScope.value ? scopeTabs.value.map((t) => 'tab-' + t.value) : ['default']))
const setScope = (v: string) => (scope.value = v as typeof scope.value)

const newMenu = computed<UiMenuGroup[]>(() => [
  { items: [{ label: __('Blank'), icon: 'lucide-file-plus', testid: 'new-blank', onSelect: () => router.push('/event-types/new') }] },
  {
    label: __('Start from a template'),
    items: eventTemplates().map((t) => ({
      label: t.label,
      icon: 'lucide-file-text',
      testid: 'new-template-' + t.id,
      onSelect: () => router.push({ path: '/event-types/new', query: { template: t.id } }),
    })),
  },
])

// Turning off a type with bookings still to come asks first and says those bookings stay (R-08).
const turningOff = ref<EventTypeRowData | null>(null)
const turnOffOpen = ref(false)
const upcomingLine = (n: number) =>
  plural(n, 'Its {0} upcoming booking stays: the invitee can still reschedule or cancel it.', 'Its {0} upcoming bookings stay: invitees can still reschedule or cancel them.')
function onToggle(r: EventTypeRowData, on: boolean) {
  if (!on && (r.upcoming || 0) > 0) {
    turningOff.value = r
    turnOffOpen.value = true
  } else toggle(r, on)
}
async function toggle(r: EventTypeRowData, on: boolean) {
  turnOffOpen.value = false
  const before = r.is_active
  r.is_active = on ? 1 : 0
  busy.value = r.name
  try {
    await setValue.submit({ doctype: EVENT_TYPE, name: r.name, fieldname: 'is_active', value: on ? 1 : 0 })
    const kept = !on && r.upcoming ? ' ' + upcomingLine(r.upcoming) : ''
    toast.success(on ? __('{0} is on.', [r.title]) : __('{0} is off. Its link shows "Page not found".', [r.title]) + kept)
  } catch (e) {
    r.is_active = before
    toast.error(errorMessage(e))
  } finally {
    busy.value = null
  }
}
async function duplicate(r: EventTypeRowData) {
  busy.value = r.name
  try {
    const source = await getDocumentCopy<Record<string, any>>(EVENT_TYPE, r.name)
    const doc: Record<string, any> = { ...source, doctype: EVENT_TYPE, title: `${String(source.title || r.title).slice(0, 130)} (copy)`, slug: '', is_active: 0, is_demo: 0 }
    for (const key of NOT_COPIED) delete doc[key]
    const copy = await insertDoc.submit({ doc })
    toast.success(__('{0} is created. It is off until you switch it on.', [copy?.title || r.title]))
    await load()
  } catch (e) {
    toast.error(errorMessage(e))
  } finally {
    busy.value = null
  }
}
const preview = (r: EventTypeRowData) => window.open(previewPath(r.url), '_blank', 'noopener')

const deleting = ref<EventTypeRowData | null>(null)
const deleteOpen = ref(false)
const deleteError = ref('')
const deleteBusy = ref(false)
function askDelete(r: EventTypeRowData) {
  deleteError.value = ''
  deleting.value = r
  deleteOpen.value = true
}
// Delete opens from a menu item that is gone by the time the dialog closes, so Reka would return focus to <body>:
// send it back to that card's Actions button instead (APG alertdialog; T-38 apg-alertdialog delete-event-type).
function deleteCloseFocus(e: Event) {
  const name = deleting.value?.name
  const el = name ? document.querySelector<HTMLElement>(`[data-testid="menu-${CSS.escape(name)}"]`) : null
  if (!el) return
  e.preventDefault()
  el.focus()
}
async function confirmDelete() {
  const r = deleting.value
  if (!r) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    await deleteDoc.submit({ doctype: EVENT_TYPE, name: r.name })
    deleteOpen.value = false
    await load()
  } catch (e) {
    deleteError.value = errorMessage(e)
  } finally {
    deleteBusy.value = false
  }
}
</script>

<template>
  <PageHeader :title="__('Event types')" :subtitle="__('Meetings people can book with you.')">
    <template #actions>
      <WatchVideo :videos="['create-event-type', 'round-robin', 'share-and-embed']" />
      <UiMenu :groups="newMenu" align="end" content-class="w-64" :aria-label="__('New event type')">
        <template #trigger>
          <UiButton variant="primary" icon="lucide-plus" icon-right="lucide-chevron-down" :label="__('New event type')" class="max-sm:w-full" data-testid="new-event-type" />
        </template>
      </UiMenu>
    </template>
  </PageHeader>

  <!-- T56-14 (fe2, additive): the list is the scope tabs' panel (APG tabs, as Bookings T-38), so Tab goes from the
       selected tab into the list it controls, never to an empty 0 px panel with no visible focus. A host without
       teams has no tabs: the same list in a plain div (one body for both, through the dynamic component). -->
  <component
    :is="showScope ? UiTabs : 'div'"
    v-bind="showScope ? { modelValue: scope, tabs: scopeTabs, variant: 'segmented', ariaLabel: __('Which event types'), 'onUpdate:modelValue': setScope } : {}"
  >
  <template v-for="slotName in listSlots" :key="slotName" #[slotName]>
  <div :class="showScope ? 'pt-6' : undefined">
  <UiDataState :state="state">
    <template #loading>
      <div aria-busy="true" data-testid="et-loading">
        <span class="sr-only">{{ __('Loading {0}', [__('Event types')]) }}</span>
        <div v-if="slow" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))] gap-6" aria-hidden="true">
          <div v-for="i in 3" :key="i" class="flex flex-col rounded-surface border border-line bg-paper-2">
            <div class="flex flex-col gap-3 p-5">
              <div class="h-5 w-2/3 rounded-control bg-sunk"></div>
              <div class="h-4 w-1/3 rounded-control bg-sunk"></div>
              <div class="h-4 w-3/4 rounded-control bg-sunk"></div>
            </div>
            <div class="flex items-center justify-between border-t border-line px-5 py-3">
              <div class="h-6 w-16 rounded-full bg-sunk"></div>
              <div class="h-6 w-20 rounded-control bg-sunk"></div>
            </div>
          </div>
        </div>
      </div>
    </template>

    <template #empty>
      <div class="max-w-[30rem] py-6" data-testid="et-empty">
        <template v-if="scope === 'team'">
          <h2 class="text-md font-semibold text-ink">{{ __('No team event types yet') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('Team event types share bookings between team members.') }}</p>
        </template>
        <template v-else>
          <h2 class="text-md font-semibold text-ink">{{ __('Create your first event type') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('An event type is a kind of meeting people can book, like a 30 minute intro call.') }}</p>
        </template>
        <UiMenu :groups="newMenu" align="start" content-class="w-64" :aria-label="__('New event type')">
          <template #trigger>
            <UiButton
              class="mt-4"
              variant="secondary"
              icon-right="lucide-chevron-down"
              :label="scope === 'team' ? __('New event type') : __('Create event type')"
              data-testid="et-empty-create"
            />
          </template>
        </UiMenu>
      </div>
    </template>

    <template #error>
      <div role="alert" class="max-w-[30rem]" data-testid="et-error">
        <h2 class="text-md font-semibold text-ink">{{ __('{0} did not load', [__('Event types')]) }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
        <p v-if="errorDetail" class="mt-1 text-sm text-ink-2">{{ errorDetail }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="et-retry" @click="load" />
      </div>
    </template>

    <template #forbidden>
      <div class="max-w-[30rem]" data-testid="et-forbidden">
        <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('Your role cannot see event types. Ask a Scheduler admin in your workspace for access.') }}</p>
        <UiButton class="mt-4" variant="secondary" to="/" :label="__('Go to Dashboard')" data-testid="et-forbidden-home" />
      </div>
    </template>

    <template #offline>
      <div class="max-w-[30rem]" data-testid="et-offline">
        <h2 class="text-md font-semibold text-ink">{{ __('You are offline') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('This page needs a connection to load. It loads when you are back online.') }}</p>
        <UiButton class="mt-4" variant="secondary" :label="__('Try again')" data-testid="et-retry" @click="load" />
      </div>
    </template>

    <div class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,20rem),1fr))] gap-6" data-testid="et-grid" :aria-busy="loading ? 'true' : undefined">
      <EventTypeCard
        v-for="r in rows"
        :key="r.name"
        :row="r"
        :show-owner="scope !== 'mine'"
        :busy="busy === r.name"
        @toggle="(v) => onToggle(r, v)"
        @edit="router.push('/event-types/' + encodeURIComponent(r.name))"
        @duplicate="duplicate(r)"
        @preview="preview(r)"
        @remove="askDelete(r)"
      />
    </div>
  </UiDataState>
  </div>
  </template>
  </component>

  <UiAlertDialog
    v-model:open="turnOffOpen"
    :title="__('Turn {0} off?', [turningOff?.title || ''])"
    :description="__('Nobody can book it while it is off, and its link shows Page not found.')"
    :confirm-label="__('Turn off')"
    :cancel-label="__('Keep it on')"
    :loading="!!turningOff && busy === turningOff.name"
    confirm-testid="turn-off-confirm"
    cancel-testid="turn-off-keep"
    data-testid="turn-off-dialog"
    @confirm="turningOff && toggle(turningOff, false)"
  >
    <p class="text-sm font-medium text-ink" data-testid="turn-off-upcoming">{{ upcomingLine(turningOff?.upcoming || 0) }}</p>
  </UiAlertDialog>

  <UiAlertDialog
    v-model:open="deleteOpen"
    :title="__('Delete {0}?', [deleting?.title || ''])"
    :description="__('People who open its link see Page not found. Past bookings stay in Bookings.')"
    :confirm-label="__('Delete event type')"
    :cancel-label="__('Keep event type')"
    :loading="deleteBusy"
    confirm-testid="delete-confirm"
    cancel-testid="delete-keep"
    data-testid="delete-dialog"
    @close-auto-focus="deleteCloseFocus"
    @confirm="confirmDelete"
  >
    <p v-if="deleteError" class="text-sm font-medium text-danger" role="alert" data-testid="delete-error">{{ deleteError }}</p>
  </UiAlertDialog>
</template>
