<script setup lang="ts">
// Assignment rules (admin only; Settings dialog, Workspace group, section key `assignment-rules`). Option C, owner
// 12 Dec 2026 (docs/assignment-rules/design/design.md §5, hallmark-fresh-review.md): the list, grouped by team, and
// the rule page (RuleEditor), which replaces the list inside the Settings pane. The address says which one shows:
// `?settings=assignment-rules` is the list, `&rule=new` a new rule, `&rule=<name>` that rule; New rule and a rule's
// name are links, so Back, a reload and a shared link work.
// The list: one group per team that has a rule (the team's name, then "Round robin event types: ..."), a rule whose
// event types span teams under "Several teams", one whose event types are no longer round robin under "Not in use".
// Each row: the rule's name (opens it) and what it covers (event types, answer, days) | who gets the meeting (people
// in turn order, "or" for load balancing) and the method | priority | the on/off switch | Delete (UiAlertDialog).
// Every group's table shares one column template; only the first shows its header (the others keep it for screen
// readers, with the team's name as the caption). Rule names are ink, not accent (review 15: with ten rules the
// switches are accent enough); they are links, underlined on hover. Under 1150 px the who line moves under the rule (three columns); under 640 px a row is four short lines. Inside a group rules keep the
// order the engine checks them (priority high to low, then title A to Z, as admin.list_assignment_rules answers).
// A host never sees this screen: the router sends them to /forbidden (lib/settings.ts admin section); the list methods
// (admin.*assignment_rule*) and the rule record (frappe.client: switch, delete) answer 403 to anyone who is not a
// workspace admin (the forbidden state below covers a role taken away while the screen is open).
// States through UiDataState: loading (nothing for a second, then three row outlines), empty (with or without round
// robin event types), error with Try again, forbidden, offline (never loaded), ready; plus the orphan note (rules but
// no round robin event type left) and the offline note (list shown, every change disabled).
// The switch acts at once (no question: no booking is lost); a refusal puts the switch back and says why in the row.
// After Create, Save or Back focus goes to the rule's name (or New rule); after Delete to the next rule's name.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter, type RouteLocationRaw } from 'vue-router'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiAlertDialog, UiBadge, UiButton, UiDataState, UiSwitch, UiTable, failureState, type UiColumn, type UiDataStatus } from '@/components/ui'
import RuleEditor from '@/components/host/assignment/RuleEditor.vue'
import { groupRules, type RuleOptions, type RuleRow } from '@/components/host/assignment/model'
import { methodLabel, scopeParts, whoText } from '@/components/host/assignment/summary'
import { createResource } from 'frappe-ui'
import { api } from '@/api'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { connection } from '@/stores/ui'

const route = useRoute()
const router = useRouter()
const RULE = 'Scheduler Assignment Rule'
const changeRule = createResource({ url: 'frappe.client.set_value' })
const deleteRule = createResource({ url: 'frappe.client.delete' })

const rules = ref<RuleRow[]>([])
const options = ref<RuleOptions | null>(null)
const loaded = ref(false)
const loading = ref(true)
const error = ref<unknown>(null)

// Loading shows nothing for the first second, then the outline (UI 44 §6.0).
const slow = ref(false)
let slowTimer: number | undefined
function startSlowTimer() {
  window.clearTimeout(slowTimer)
  slow.value = false
  slowTimer = window.setTimeout(() => (slow.value = true), 1000)
}

async function loadOptions() {
  try {
    const r = await api.get<RuleOptions>('admin.get_assignment_rule_options', {})
    options.value = { ...r, event_types: Array.isArray(r?.event_types) ? r.event_types : [] }
  } catch {
    // The list still shows (as one group); the rule page loads the options again when it opens.
  }
}

let seq = 0
async function load() {
  const my = ++seq
  loading.value = true
  error.value = null
  if (!loaded.value) startSlowTimer()
  try {
    const [r] = await Promise.all([api.get<RuleRow[]>('admin.list_assignment_rules', {}), loadOptions()])
    if (my === seq) {
      rules.value = Array.isArray(r) ? r : []
      loaded.value = true
    }
  } catch (e) {
    if (my === seq) error.value = e
  } finally {
    if (my === seq) {
      loading.value = false
      restoreFocus()
    }
  }
}
onMounted(load)
// "It loads when you are back online": a list that never loaded tries again when the link returns.
watch(
  () => connection.offline,
  (off) => {
    if (!off && !loaded.value && !loading.value) load()
  },
)

const state = computed<UiDataStatus>(() => {
  if (loaded.value) return rules.value.length ? 'ready' : 'empty'
  if (error.value) return failureState(error.value)
  return 'loading'
})
// Unknown (the options did not load) counts as "there are some": the rule page says more if not.
const hasRoundRobin = computed(() => !options.value || options.value.event_types.length > 0)
const orphaned = computed(() => !!options.value && options.value.event_types.length === 0 && rules.value.length > 0)
const offline = computed(() => connection.offline)
const showNew = computed(() => (state.value === 'ready' || state.value === 'empty') && hasRoundRobin.value)
const groups = computed(() => groupRules(rules.value, options.value))

// -- which page: the list, or a rule (the `rule` query value) --
const ruleParam = computed(() => {
  const v = route.query.rule
  return typeof v === 'string' && v ? v : null
})
const editRule = computed(() => (ruleParam.value && ruleParam.value !== 'new' ? rules.value.find((r) => r.name === ruleParam.value) || null : null))
const editorState = computed<UiDataStatus>(() => {
  if (ruleParam.value === 'new' || loaded.value) return 'ready'
  if (error.value) return failureState(error.value)
  return 'loading'
})
const notFound = computed(() => !!ruleParam.value && ruleParam.value !== 'new' && loaded.value && !editRule.value)
const ruleTo = (name: string): RouteLocationRaw => ({ path: route.path, query: { ...route.query, rule: name } })
const listTo = (): RouteLocationRaw => {
  const { rule: _r, ...query } = route.query
  return { path: route.path, query }
}

// Under 640 px UiTable restacks a row into four short lines (title and switch; what it covers; who; priority and
// Delete). Under 1150 px the Settings pane is too narrow for five columns (DR2-04: the Delete column was cut off at
// 768 to 1024 px), so the table keeps three: the rule with who gets the meeting under it | On | Priority and Delete.
// Read from media queries so each control is rendered once (no hidden twin with the same test id).
const STACKED = '(max-width: 639.98px)'
const COMPACT = '(max-width: 1149.98px)'
const mqStacked = typeof window.matchMedia === 'function' ? window.matchMedia(STACKED) : null
const mqCompact = typeof window.matchMedia === 'function' ? window.matchMedia(COMPACT) : null
const stacked = ref(!!mqStacked?.matches)
const compact = ref(!!mqCompact?.matches)
const onMq = () => {
  stacked.value = !!mqStacked?.matches
  compact.value = !!mqCompact?.matches
}
mqStacked?.addEventListener?.('change', onMq)
mqCompact?.addEventListener?.('change', onMq)

// One column template for every group's table (table-layout fixed; the widths ride on each column). The short columns
// have fixed rem widths that hold their header word and control (switch, 32 px Delete button); the text columns share
// the rest, so the table never grows wider than the pane.
const columns = computed<UiColumn[]>(() =>
  compact.value
    ? [
        { key: 'rule', label: __('Rule'), primary: true },
        { key: 'enabled', label: __('On'), action: true, class: 'sm:w-[4.5rem]' },
        { key: 'meta', label: __('Priority'), class: 'sm:w-[6.5rem]' },
      ]
    : [
        { key: 'rule', label: __('Rule'), primary: true, class: 'w-[60%]' },
        { key: 'who', label: __('Who gets the meeting'), class: 'w-[40%]' },
        { key: 'priority', label: __('Priority'), num: true, align: 'right', class: 'w-[5.5rem]' },
        { key: 'enabled', label: __('On'), action: true, class: 'w-[4.5rem]' },
        { key: 'actions', label: __('Delete'), align: 'right', class: 'w-[4.5rem]' },
      ],
)

// Groups after the first keep their header row for screen readers and for the fixed column widths, at no height
// and without visible text (a visually hidden thead would leave the table layout, and the columns would drift).
const HEAD_HIDDEN = 'ui-head-hidden [&_th]:border-0 [&_th]:p-0 [&_th]:leading-[0] [&_th]:text-transparent'

const isOn = (r: RuleRow) => r.enabled === true || Number(r.enabled) === 1
const hostNames = (r: RuleRow) => (r.hosts || []).map((h) => h.display_name || h.host)
const isRoundRobin = (r: RuleRow) => r.rule !== 'Load Balancing'
const scope = (r: RuleRow) => scopeParts(r)

// -- focus when the list comes back (after Create, Save, Back or Delete) --
let focusTarget: string | null = null
function titleButton(name: string): HTMLElement | null {
  return document.querySelector<HTMLElement>(`[data-testid="rule-row-${CSS.escape(name)}"] [data-testid="rule-title"]`)
}
function newButton(): HTMLElement | null {
  return document.querySelector<HTMLElement>('[data-testid="rule-new"], [data-testid="rules-empty-new"]')
}
function restoreFocus() {
  if (focusTarget === null || ruleParam.value) return
  nextTick(() => {
    const t = focusTarget
    if (t === null) return
    const el = t ? titleButton(t) : newButton()
    if (el) {
      el.focus()
      focusTarget = null
    }
  })
}
watch(ruleParam, (now, before) => {
  if (now) {
    // Opened: where to come back to.
    focusTarget = now === 'new' ? '' : now
    return
  }
  if (before) restoreFocus()
}, { immediate: true })
function onSaved(row: { name: string }) {
  focusTarget = row?.name || ''
  load()
}

// -- On / off --
const busy = ref<Record<string, boolean>>({})
const rowError = ref<Record<string, string>>({})

function firstFieldMessage(e: unknown): string {
  const f = (e as { data?: { fields?: unknown } } | null)?.data?.fields
  if (f && typeof f === 'object' && !Array.isArray(f)) {
    const first = Object.values(f as Record<string, unknown>).find(Boolean)
    if (first) return Array.isArray(first) ? String(first[0]) : String(first)
  }
  return ''
}
async function setEnabled(r: RuleRow, on: boolean) {
  const before = r.enabled
  r.enabled = on ? 1 : 0
  busy.value = { ...busy.value, [r.name]: true }
  rowError.value = { ...rowError.value, [r.name]: '' }
  try {
    // switching off always saves; switching on is refused with the fields of a rule that no longer passes its checks
    await changeRule.submit({ doctype: RULE, name: r.name, fieldname: 'disabled', value: on ? 0 : 1 })
  } catch (e) {
    r.enabled = before
    const status = Number((e as { status?: unknown } | null)?.status)
    const lost = connection.offline || (e as { name?: string } | null)?.name === 'TypeError' || [0, 502, 503, 504].includes(status)
    rowError.value = {
      ...rowError.value,
      [r.name]: lost ? __('Not changed. Check your connection, then try again.') : __('Not changed. {0}', [firstFieldMessage(e) || errorMessage(e)]),
    }
  } finally {
    busy.value = { ...busy.value, [r.name]: false }
  }
}

// -- Delete --
const deleting = ref<RuleRow | null>(null)
const deleteOpen = ref(false)
const deleteBusy = ref(false)
const deleteError = ref('')
let focusAfterDelete: string | null = null

function askDelete(r: RuleRow) {
  deleting.value = r
  deleteError.value = ''
  focusAfterDelete = null
  deleteOpen.value = true
}
async function confirmDelete() {
  const r = deleting.value
  if (!r) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    await deleteRule.submit({ doctype: RULE, name: r.name })
    // The next rule in reading order (groups, then rows), else the one before.
    const order = groups.value.flatMap((g) => g.rules.map((x) => x.name))
    const i = order.indexOf(r.name)
    rules.value = rules.value.filter((x) => x.name !== r.name)
    const rest = order.filter((n) => n !== r.name)
    focusAfterDelete = rest[i] || rest[i - 1] || ''
    deleteOpen.value = false
  } catch (e) {
    deleteError.value = __('Not deleted. {0}', [errorMessage(e)])
  } finally {
    deleteBusy.value = false
  }
}
function onDeleteCloseFocus(e: Event) {
  if (focusAfterDelete === null) return // kept: focus goes back to the Delete button
  e.preventDefault()
  const name = focusAfterDelete
  focusAfterDelete = null
  nextTick(() => (name ? titleButton(name) : newButton())?.focus())
}

onBeforeUnmount(() => {
  window.clearTimeout(slowTimer)
  mqStacked?.removeEventListener?.('change', onMq)
  mqCompact?.removeEventListener?.('change', onMq)
})
</script>

<template>
  <div data-testid="page-assignment-rules">
    <!-- The rule page (New or Edit) in place of the list. -->
    <template v-if="ruleParam">
      <UiDataState :state="editorState" :label="__('Assignment rules')" :error="error" :rows="4" data-testid="rule-editor-state" @retry="load">
        <div v-if="notFound" class="max-w-[32rem] py-2" data-testid="rule-not-found">
          <h1 class="text-xl font-semibold text-ink">{{ __('This rule is not here') }}</h1>
          <p class="mt-1 text-sm text-ink-2">{{ __('It may have been deleted. The list shows every rule there is.') }}</p>
          <UiButton class="mt-4" :to="listTo()" replace :label="__('Back to {0}', [__('Assignment rules')])" data-testid="rule-not-found-back" />
        </div>
        <RuleEditor v-else :key="ruleParam" :rule="editRule" :options="options" @saved="onSaved" @options="(o: RuleOptions) => (options = o)" />
      </UiDataState>
    </template>

    <template v-else>
      <PageHeader
        :title="__('Assignment rules')"
        :subtitle="__('Rules send round robin bookings to the hosts you choose, by event type, the invitee\'s answer or the day.')"
        subtitle-testid="rules-note"
      >
        <template v-if="showNew" #actions>
          <UiButton variant="primary" icon="lucide-plus" :label="__('New rule')" :to="ruleTo('new')" :disabled="offline" data-testid="rule-new" />
        </template>
      </PageHeader>

      <UiDataState :state="state" :label="__('Assignment rules')" :error="error" data-testid="rules-state" @retry="load">
        <template #loading>
          <div data-testid="rules-loading">
            <span class="sr-only">{{ __('Loading {0}', [__('Assignment rules')]) }}</span>
            <div v-if="slow" class="flex flex-col divide-y divide-line" aria-hidden="true">
              <div v-for="i in 3" :key="i" class="flex flex-col gap-2 py-4">
                <div class="h-4 w-48 max-w-full rounded-control bg-sunk"></div>
                <div class="h-3 w-72 max-w-full rounded-control bg-sunk"></div>
              </div>
            </div>
          </div>
        </template>

        <template #empty>
          <div v-if="hasRoundRobin" class="max-w-[32rem] py-6" data-testid="rules-empty">
            <h2 class="text-md font-semibold text-ink">{{ __('No assignment rules yet') }}</h2>
            <p class="mt-1 text-sm text-ink-2">
              {{
                __(
                  'A rule sends round robin bookings to the hosts you choose, by event type, the invitee\'s answer or the day. Without rules, each round robin event type picks from its own hosts.',
                )
              }}
            </p>
            <UiButton class="mt-4" variant="primary" icon="lucide-plus" :label="__('New rule')" :to="ruleTo('new')" :disabled="offline" data-testid="rules-empty-new" />
          </div>
          <div v-else class="max-w-[32rem] py-6" data-testid="rules-no-rr">
            <h2 class="text-md font-semibold text-ink">{{ __('No round robin event types yet') }}</h2>
            <p class="mt-1 text-sm text-ink-2">{{ __('Rules work on round robin event types. Make a team, then make a round robin event type for it.') }}</p>
            <UiButton class="mt-4" to="/teams" :label="__('Open Teams')" data-testid="rules-no-rr-teams" />
          </div>
        </template>

        <template #error>
          <div role="alert" class="max-w-[30rem] py-2" data-testid="rules-error">
            <h2 class="text-md font-semibold text-ink">{{ __('Assignment rules did not load') }}</h2>
            <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
            <UiButton class="mt-4" :label="__('Try again')" data-testid="rules-retry" @click="load" />
          </div>
        </template>

        <template #forbidden>
          <div class="max-w-[30rem] py-2" data-testid="rules-forbidden">
            <h2 class="text-md font-semibold text-ink">{{ __('You cannot see this') }}</h2>
            <p class="mt-1 text-sm text-ink-2">{{ __('Only Scheduler admins can see assignment rules. Ask a Scheduler admin in your workspace for access.') }}</p>
            <UiButton class="mt-4" to="/" :label="__('Go to Dashboard')" />
          </div>
        </template>

        <template #offline>
          <div class="max-w-[30rem] py-2" data-testid="rules-offline">
            <h2 class="text-md font-semibold text-ink">{{ __('You are offline') }}</h2>
            <p class="mt-1 text-sm text-ink-2">{{ __('This page needs a connection to load. It loads when you are back online.') }}</p>
            <UiButton class="mt-4" :label="__('Try again')" data-testid="rules-retry" @click="load" />
          </div>
        </template>

        <p v-if="offline" class="mb-4 text-sm text-ink-2" data-testid="rules-offline-note">
          {{ __('You are offline. Rules can be changed again when you are back online.') }}
        </p>
        <p v-if="orphaned" class="mb-4 text-sm text-ink-2" data-testid="rules-orphan-note">
          {{ __('None of these rules can be used now: no round robin event type is left. Make one, or delete the rules.') }}
        </p>

        <div class="flex flex-col" data-testid="rules-list">
          <section
            v-for="(g, gi) in groups"
            :key="g.key"
            :aria-labelledby="g.title ? 'rules-group-' + g.key : undefined"
            :class="gi ? 'mt-10' : ''"
            :data-testid="'rules-group-' + (g.kind === 'team' ? g.key : g.kind)"
          >
            <template v-if="g.title">
              <h2 :id="'rules-group-' + g.key" class="text-md font-semibold text-ink">{{ g.title }}</h2>
              <p v-if="g.kind === 'team'" class="mt-0.5 text-sm text-ink-2" data-testid="rules-group-types">
                {{ __('Round robin event types: {0}', [g.types.join(', ')]) }}
              </p>
              <p v-else-if="g.kind === 'unused' && !orphaned" class="mt-0.5 text-sm text-ink-2" data-testid="rules-unused-note">
                {{ __('Their event types are no longer round robin, so these rules pick no one. Edit them, or delete them.') }}
              </p>
            </template>
            <UiTable
              :columns="columns"
              :rows="g.rules"
              row-key="name"
              :hover="false"
              :caption="g.title || __('Assignment rules')"
              :row-testid="(r) => 'rule-row-' + r.name"
              class="[&_table]:table-fixed"
              :class="[g.title ? 'mt-2' : '', gi && !stacked ? HEAD_HIDDEN : '']"
            >
              <template #cell-rule="{ row: r }">
                <div class="flex min-w-0 flex-col items-start gap-0.5">
                  <!-- The quiet link's own padding is pulled back on the row (not on the link: a negative margin on it
                       makes its row one margin too narrow and cuts the title). Long titles wrap. The row is pulled up
                       by the button's own top space so the name's first line shares a top with the other cells (DR2-10);
                       the button stays 32 px tall. -->
                  <div class="-ms-3 flex sm:-mt-1.5 min-w-0 max-w-full flex-wrap items-center gap-x-2 gap-y-1">
                    <UiButton
                      variant="quiet"
                      size="sm"
                      class="h-auto max-w-full py-1 font-semibold !text-ink hover:underline"
                      :to="ruleTo(r.name)"
                      :disabled="offline"
                      :aria-label="__('Edit {0}', [r.title])"
                      data-testid="rule-title"
                      ><span class="whitespace-normal text-start [overflow-wrap:anywhere]">{{ r.title }}</span></UiButton
                    >
                    <UiBadge v-if="!isOn(r)" data-testid="rule-off">{{ __('Off') }}</UiBadge>
                  </div>
                  <p class="text-sm font-normal text-ink-2" data-testid="rule-scope">
                    <span data-testid="rule-event-types">{{ scope(r).types }}</span
                    ><template v-if="scope(r).condition">, <span data-testid="rule-condition">{{ scope(r).condition }}</span></template
                    >, <span data-testid="rule-days">{{ scope(r).days }}</span>
                  </p>
                  <template v-if="compact">
                    <p class="text-sm font-normal text-ink-2">
                      <span data-testid="rule-method">{{ methodLabel(r.rule) }}</span>: <span data-testid="rule-hosts">{{ whoText(r.rule, hostNames(r)) }}</span>
                    </p>
                    <p v-if="isRoundRobin(r) && r.last_host_name" class="text-sm text-ink-2" data-testid="rule-last-host">
                      {{ __('Last assigned: {0}', [r.last_host_name]) }}
                    </p>
                  </template>
                  <p v-if="rowError[r.name]" role="alert" class="text-sm font-medium text-danger" data-testid="rule-row-error">{{ rowError[r.name] }}</p>
                </div>
              </template>

              <template #cell-who="{ row: r }">
                <div class="flex min-w-0 flex-col gap-0.5">
                  <span class="text-ink" :title="hostNames(r).length > 3 ? hostNames(r).join(', ') : undefined" data-testid="rule-hosts">{{
                    whoText(r.rule, hostNames(r))
                  }}</span>
                  <span class="text-ink-2" data-testid="rule-method">{{ methodLabel(r.rule) }}</span>
                  <span v-if="isRoundRobin(r) && r.last_host_name" class="text-ink-2" data-testid="rule-last-host">{{
                    __('Last assigned: {0}', [r.last_host_name])
                  }}</span>
                </div>
              </template>

              <template #cell-priority="{ row: r }">
                <span class="tabular-nums text-ink" data-testid="rule-priority">{{ r.priority }}</span>
              </template>

              <template #cell-meta="{ row: r }">
                <!-- Pulled up like the rule's name (the Delete button centres the number in its 32 px), so the row's
                     first lines share a top in the three-column table too (DR2-10). -->
                <span class="inline-flex items-center gap-2 sm:relative sm:-top-1.5">
                  <span class="tabular-nums text-ink" data-testid="rule-priority">{{ r.priority }}</span>
                  <UiButton
                    variant="quiet"
                    size="sm"
                    icon="lucide-trash-2"
                    class="-me-2 text-ink-2 max-sm:me-0"
                    :disabled="offline"
                    :aria-label="__('Delete {0}', [r.title])"
                    data-testid="rule-delete"
                    @click="askDelete(r)"
                  />
                </span>
              </template>

              <template #cell-enabled="{ row: r }">
                <UiSwitch
                  :model-value="isOn(r)"
                  :disabled="!!busy[r.name] || offline"
                  :aria-label="__('Use {0}', [r.title])"
                  data-testid="rule-enabled"
                  @update:model-value="(v: boolean) => setEnabled(r, v)"
                />
              </template>

              <template #cell-actions="{ row: r }">
                <UiButton
                  variant="quiet"
                  size="sm"
                  icon="lucide-trash-2"
                  class="-me-2 text-ink-2"
                  :disabled="offline"
                  :aria-label="__('Delete {0}', [r.title])"
                  data-testid="rule-delete"
                  @click="askDelete(r)"
                />
              </template>
            </UiTable>
          </section>
        </div>

        <p class="mt-6 max-w-[48rem] text-sm text-ink-2" data-testid="rules-how">
          {{ __('When no rule fits, or none that fits has a host free, the event type picks from its own hosts.') }}
        </p>
      </UiDataState>
    </template>

    <UiAlertDialog
      v-model:open="deleteOpen"
      :title="__('Delete {0}?', [deleting?.title || ''])"
      :description="__('New bookings no longer follow this rule. Bookings it already assigned keep their host.')"
      :confirm-label="__('Delete rule')"
      :cancel-label="__('Keep rule')"
      :loading="deleteBusy"
      confirm-testid="rule-delete-confirm"
      cancel-testid="rule-delete-keep"
      data-testid="rule-delete-dialog"
      @confirm="confirmDelete"
      @close-auto-focus="onDeleteCloseFocus"
    >
      <p v-if="deleteError" role="alert" class="text-sm font-medium text-danger" data-testid="rule-delete-error">{{ deleteError }}</p>
    </UiAlertDialog>
  </div>
</template>
