<script setup lang="ts">
// The New / Edit assignment rule page (Option C, owner 12 Dec 2026; docs/assignment-rules/design/design.md §5.2 and
// hallmark-fresh-review.md). A page inside the Settings pane that replaces the rule list, not a dialog on top of the
// Settings dialog. The address carries it (`?settings=assignment-rules&rule=new` or `&rule=<name>`), so Back, a reload
// and a shared link work; AssignmentRules.vue shows the list or this page by the `rule` value.
// Layout: Back and the h1; the rule in one plain sentence (ruleSentence, three lines reserved, two from 1024 px where the
// columns are wide (DR2-10: the page fits 1280 x 720), so the form rarely jumps;
// not a live region: the save button points at it with aria-describedby); Rule name; then two plain columns from
// 1024 px: "Which bookings" (Team first, that team's round robin event types with Select all, the optional invitee's
// answer with its answers under the legend "Answer is", the optional days) and "Who gets the meeting" (the method as a
// two-way choice with one line that follows it, the hosts in order, a one-click "+ Name" for up to six rotating hosts
// or the search box, then Priority). One column below 1024 px. Cancel and Create rule / Save rule sit in a bar pinned
// to the bottom of the Settings pane, outside the part that scrolls (teleported into SettingsDialog's
// `settings-pane-foot`), in the same order at every width; the scroll area keeps the bar's height as
// scroll-padding-bottom so a focused field is never under it.
// Nothing is dropped silently and nothing is red on open: changing Team with ticked event types asks first; a ticked
// event type that is no longer round robin shows as a ticked box with ", no longer round robin" and one calm line;
// a question or host that a change of event types breaks shows its error after that change (or on Save).
// Leaving with changes asks "Discard your changes?" (UiAlertDialog): Back, Cancel, Escape and the Settings close
// button, another Settings section, the browser's Back (a router guard on the query change) and a reload
// (beforeunload).
// Keyboard and focus: New focuses Rule name, Edit the h1 (so the sentence is read next). Tab: Back, Rule name, the
//   left column, the right column, Priority, Cancel, the primary button. Enter in Rule name or Priority saves. Host
//   rows: UiOrderedList (Move up, Move down, Remove). Escape closes Settings (asking first when changed).
// Kit parts only (components/ui): UiForm, UiInput, UiSelect, UiCheckbox, UiTextarea, UiToggleGroup, UiOrderedList,
// UiCombobox, UiNumberField, UiButton, UiLink, UiAlertDialog, UiDataState.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter, type RouteLocationRaw } from 'vue-router'
import { createResource } from 'frappe-ui'
import { __, plural } from '@/i18n'
import {
  UiAlertDialog,
  UiButton,
  UiCheckbox,
  UiCombobox,
  UiDataState,
  UiForm,
  UiInput,
  UiLink,
  UiNumberField,
  UiOrderedList,
  UiSelect,
  UiTextarea,
  UiToggleGroup,
  failureState,
  type UiDataStatus,
} from '@/components/ui'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { connection } from '@/stores/ui'
import {
  PRIORITY_MAX,
  PRIORITY_MIN,
  SEVERAL,
  checkedTypes,
  errorKeysInOrder,
  formFromRule,
  hostChoices,
  isActiveType,
  isChoice,
  liveErrors,
  payload,
  pickedQuestion,
  sharedQuestions,
  snapshot,
  staleTypes,
  teamOfTypes,
  teamsOf,
  typesOfTeam,
  validate,
  type RuleForm,
  type RuleHost,
  type RuleOptions,
  type RuleRow,
} from './model'
import { WEEKDAYS, ruleSentence, typesText, weekdayName } from './summary'

const props = defineProps<{ rule: RuleRow | null; options: RuleOptions | null }>()
const emit = defineEmits<{ saved: [{ name: string }]; options: [RuleOptions] }>()

// Saved through frappe.client: the rule's controller names every wrong field (`hosts.<i>` names one host row).
const RULE = 'Scheduler Assignment Rule'
const insertRule = createResource<{ name: string }>({ url: 'frappe.client.insert' })
const changeRule = createResource<{ name: string }>({ url: 'frappe.client.set_value' })

const route = useRoute()
const router = useRouter()

/** The most hosts offered as one-click buttons; more get the search box. */
const QUICK_ADD_MAX = 6

const opts = ref<RuleOptions | null>(props.options)
const optsError = ref<unknown>(null)
const form = ref<RuleForm>(formFromRule(props.rule))
const initial = ref(snapshot(form.value))
const submitted = ref<Record<string, string>>({})
const attempted = ref(false)
/** The admin changed the event types or the team: problems that change makes show from now on. */
const typesTouched = ref(false)
const notSaved = ref('')
const saving = ref(false)
const isNew = computed(() => !props.rule)
const dirty = computed(() => snapshot(form.value) !== initial.value)

let seq = 0
async function loadOptions() {
  const my = ++seq
  optsError.value = null
  try {
    const r = await api.get<RuleOptions>('admin.get_assignment_rule_options', {})
    if (my !== seq) return
    opts.value = { ...r, event_types: Array.isArray(r?.event_types) ? r.event_types : [] }
    emit('options', opts.value)
    focusFirstIfOutside()
  } catch (e) {
    if (my === seq) optsError.value = e
  }
}
const optState = computed<UiDataStatus>(() => (opts.value ? 'ready' : optsError.value ? failureState(optsError.value) : 'loading'))

// -- team: one by default, "Several teams" the last choice. On Edit it comes from the stored event types. --
const teams = computed(() => teamsOf(opts.value))
const team = ref<string | null>(null)
watch(
  opts,
  (o) => {
    if (!o || team.value !== null) return
    team.value = teamOfTypes(o, form.value.event_types) ?? teams.value[0]?.id ?? null
  },
  { immediate: true },
)
const teamTitle = (id: string | null) => teams.value.find((t) => t.id === id)?.title || ''
const teamOptions = computed(() => [...teams.value.map((t) => ({ label: t.title, value: t.id })), { label: __('Several teams'), value: SEVERAL }])

const teamAskOpen = ref(false)
const teamAsk = ref<{ to: string; dropped: string[] } | null>(null)
function onTeam(v: string | number | null) {
  const next = v === null || v === undefined ? '' : String(v)
  if (next === team.value) return
  const keep = new Set(typesOfTeam(opts.value, next).map((e) => e.name))
  const known = new Set((opts.value?.event_types || []).map((e) => e.name))
  const dropped = form.value.event_types.filter((n) => known.has(n) && !keep.has(n))
  if (!dropped.length) {
    team.value = next
    return
  }
  teamAsk.value = { to: next, dropped }
  teamAskOpen.value = true
}
function confirmTeam() {
  const a = teamAsk.value
  if (!a) return
  form.value.event_types = form.value.event_types.filter((n) => !a.dropped.includes(n))
  team.value = a.to
  typesTouched.value = true
  teamAskOpen.value = false
}
const teamAskText = computed(() => {
  const a = teamAsk.value
  if (!a) return ''
  const titles = a.dropped.map(titleOf)
  return plural(titles.length, '{0} is unticked.', '{0} are unticked.', typesText(titles))
})

// -- event types: the team's round robin types; "Several teams" lists them under each team's name --
function titleOf(name: string): string {
  return opts.value?.event_types.find((e) => e.name === name)?.title || props.rule?.event_types.find((e) => e.name === name)?.title || name
}
interface TypeRow {
  name: string
  title: string
  /** Shown after the title: ", off" or ", no longer round robin". */
  note?: string
}
const typeGroups = computed<{ title: string; rows: TypeRow[] }[]>(() => {
  const row = (e: { name: string; title: string; is_active?: number | boolean }): TypeRow => ({
    name: e.name,
    title: e.title,
    note: isActiveType(e) ? undefined : __(', off'),
  })
  if (team.value === SEVERAL) return teams.value.map((t) => ({ title: t.title, rows: t.types.map(row) }))
  return [{ title: '', rows: typesOfTeam(opts.value, team.value).map(row) }]
})
const visibleNames = computed(() => typeGroups.value.flatMap((g) => g.rows.map((r) => r.name)))
/** Ticked types the list above does not show: no longer round robin (stale), or (rarely) of another team. */
const extraRows = computed<TypeRow[]>(() => {
  const shown = new Set(visibleNames.value)
  const stale = new Set(staleTypes(opts.value, form.value))
  return form.value.event_types
    .filter((n) => !shown.has(n))
    .map((n) => ({
      name: n,
      title: titleOf(n),
      note: stale.has(n) ? __(', no longer round robin') : __(', {0}', [teamTitle(teamOfTypes(opts.value, [n]))]),
    }))
})
const staleTitles = computed(() => staleTypes(opts.value, form.value).map(titleOf))
const isTicked = (name: string) => form.value.event_types.includes(name)
function setTypes(set: Set<string>) {
  // Kept in the options' order, so the first ticked type is the one questions and hosts read first.
  const order = [...(opts.value?.event_types || []).map((e) => e.name), ...form.value.event_types]
  form.value.event_types = [...new Set(order)].filter((n) => set.has(n))
  typesTouched.value = true
}
function toggleType(name: string, on: boolean | 'indeterminate') {
  const set = new Set(form.value.event_types)
  if (on === true) set.add(name)
  else set.delete(name)
  setTypes(set)
}
const allTicked = computed(() => visibleNames.value.length > 0 && visibleNames.value.every(isTicked))
function selectAll() {
  const set = new Set(form.value.event_types)
  if (allTicked.value) for (const n of [...visibleNames.value, ...extraRows.value.map((r) => r.name)]) set.delete(n)
  else for (const n of visibleNames.value) set.add(n)
  setTypes(set)
}
const checked = computed(() => checkedTypes(opts.value, form.value))

// -- the invitee's answer --
const shared = computed(() => sharedQuestions(opts.value, form.value))
const question = computed(() => pickedQuestion(opts.value, form.value, props.rule))
const questionOptions = computed(() => {
  const list = shared.value.map((q) => ({ label: q.label, value: q.key }))
  const q = question.value
  if (q && !list.some((o) => o.value === q.key)) list.push({ label: q.label, value: q.key })
  return [{ label: __('Any answer'), value: '' }, ...list]
})
// A picked question is never "disabled" or told to choose an event type (the designer's bug 2): its value shows.
const questionDisabled = computed(() => !form.value.question_key && (!checked.value.length || !shared.value.length))
const questionHelp = computed(() => {
  if (form.value.question_key) return undefined
  if (!checked.value.length) return __('Choose an event type first.')
  if (!shared.value.length) return __('These event types have no booking question in common. Choose fewer event types, or add the same question to each.')
  return undefined
})
function onQuestion(v: string | number | null) {
  const key = v === null || v === undefined ? '' : String(v)
  if (key === form.value.question_key) return
  // Another question: the old answers belong to the old question.
  form.value.question_key = key
  form.value.answer_values = []
  form.value.answers_text = ''
}
const answerChoices = computed(() => {
  const q = question.value
  if (!q || !isChoice(q)) return []
  // The question's choices are not known (none of its event types is listed any more): the stored answers as they are.
  if (!q.options.length) return form.value.answer_values.map((v) => ({ value: v, label: v }))
  const list = q.options.map((o) => ({ value: o, label: o }))
  const known = new Set(q.options.map((o) => o.toLowerCase()))
  for (const v of form.value.answer_values) {
    if (!known.has(v.toLowerCase())) list.push({ value: v, label: __('{0} (no longer a choice)', [v]) })
  }
  return list
})
const isAnswer = (v: string) => form.value.answer_values.some((x) => x.toLowerCase() === v.toLowerCase())
function toggleAnswer(v: string, on: boolean | 'indeterminate') {
  form.value.answer_values = answerChoices.value
    .filter((c) => (c.value.toLowerCase() === v.toLowerCase() ? on === true : isAnswer(c.value)))
    .map((c) => c.value)
}

// -- days --
const DAY_IDS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']
// The button shows the short name and is named by the long one (hidden text, not aria-label, so the visible words stay
// part of the name: WCAG 2.5.3).
const dayOptions = WEEKDAYS.map((d, i) => ({ value: d, label: weekdayName(i, 'short'), testid: 'rf-day-' + DAY_IDS[i] }))
const longDay = (d: string) => weekdayName(WEEKDAYS.indexOf(d as (typeof WEEKDAYS)[number]), 'long')
const daysHelp = computed(() =>
  opts.value?.time_zone
    ? __('Day of the meeting ({0}). None picked means every day.', [opts.value.time_zone])
    : __('Day of the meeting, in the workspace time zone. None picked means every day.'),
)
function onDays(v: string | string[]) {
  const set = new Set(Array.isArray(v) ? v : [v])
  form.value.days = WEEKDAYS.filter((d) => set.has(d))
}

// -- who gets the meeting --
const methodOptions = computed(() => [
  { value: 'Round Robin', label: __('Round robin'), testid: 'rf-method-round-robin' },
  { value: 'Load Balancing', label: __('Load balancing'), testid: 'rf-method-load-balancing' },
])
const methodHelp = computed(() =>
  form.value.rule === 'Load Balancing'
    ? __('The free host with the fewest upcoming meetings gets it. Ties go to the higher host.')
    : __('Hosts take turns from the top. A busy host is skipped.'),
)
const choices = computed(() => hostChoices(opts.value, form.value))
const remaining = computed(() => {
  const inList = new Set(form.value.hosts.map((h) => h.host))
  return choices.value.filter((h) => !inList.has(h.host))
})
// One click per host while the ticked event types rotate few hosts; the search box for more. Counted on every
// rotating host (not only the ones left), so the control does not change while hosts are added.
const quickAdd = computed(() => choices.value.length <= QUICK_ADD_MAX)
const addOptions = computed(() => remaining.value.map((h) => ({ label: h.display_name || h.host, value: h.host })))
function addHost(v: string | number | null) {
  if (v === null || v === undefined || v === '') return
  const h = choices.value.find((x) => x.host === String(v))
  if (!h || form.value.hosts.some((x) => x.host === h.host)) return
  form.value.hosts = [...form.value.hosts, { host: h.host, display_name: h.display_name || h.host, ...(h.photo ? { photo: h.photo } : {}) } as RuleHost]
  focusAdd()
}
// After an add, focus stays on the add control (the next "+ Name", or the search box) so the next host is one key away.
function focusAdd() {
  nextTick(() => {
    const el = () => editorEl()?.querySelector<HTMLElement>('[data-testid="rf-host-add"]:is(input, button), [data-testid="rf-host-add"] button')
    const target = el() || editorEl()?.querySelector<HTMLElement>('[data-testid="rf-host-0"] [data-ol-action="remove"]')
    target?.focus()
  })
}
const lastHostLine = computed(() =>
  props.rule && form.value.rule === 'Round Robin' && props.rule.last_host_name
    ? __('Last assigned: {0}. The next booking starts after them.', [props.rule.last_host_name])
    : '',
)

// -- the sentence --
const sentence = computed(() => {
  const f = form.value
  const titles = f.event_types.map(titleOf)
  const vis = visibleNames.value
  const every = vis.length >= 2 && vis.every(isTicked) && f.event_types.length === vis.length
  const q = question.value
  return ruleSentence({
    types: titles,
    everyOf: every ? { team: team.value === SEVERAL ? '' : teamTitle(team.value) } : null,
    question: q ? { label: q.label, type: q.type } : null,
    answers: q ? (isChoice(q) ? f.answer_values : f.answers_text.split('\n').map((x) => x.trim())) : [],
    days: f.days,
    method: f.rule,
    hosts: f.hosts.map((h) => h.display_name || h.host),
    off: !!props.rule && !(props.rule.enabled === true || Number(props.rule.enabled) === 1),
  })
})

// -- errors: what a change broke (after the change), then what Save or the server said (cleared as the admin edits) --
const errors = computed<Record<string, string>>(() => ({
  ...(typesTouched.value || attempted.value ? liveErrors(opts.value, form.value) : {}),
  ...submitted.value,
}))
const errorKeys = computed(() => errorKeysInOrder(errors.value))
const showSummary = computed(() => attempted.value && errorKeys.value.length > 3)

function drop(match: (k: string) => boolean) {
  const keys = Object.keys(submitted.value)
  if (!keys.some(match)) return
  submitted.value = Object.fromEntries(Object.entries(submitted.value).filter(([k]) => !match(k)))
}
const isHostKey = (k: string) => k === 'hosts' || k.startsWith('hosts.')
watch(() => form.value.title, () => drop((k) => k === 'title'))
watch(
  () => form.value.event_types.join('\n'),
  () => drop((k) => k === 'event_types' || k === 'question_key' || k.startsWith('hosts.')),
)
watch(() => form.value.question_key, () => drop((k) => k === 'question_key' || k === 'answer_values'))
watch(() => form.value.answer_values.join('\n') + '\u0000' + form.value.answers_text, () => drop((k) => k === 'answer_values'))
watch(() => form.value.days.join(','), () => drop((k) => k === 'days'))
watch(() => form.value.rule, () => drop((k) => k === 'rule'))
watch(() => form.value.hosts.map((h) => h.host).join(','), () => drop(isHostKey))
watch(() => form.value.priority, () => drop((k) => k === 'priority'))

const LABELS: Record<string, string> = {
  title: 'Rule name',
  event_types: 'Event types',
  question_key: "Invitee's answer",
  answer_values: 'Answer is',
  days: 'Days',
  rule: 'How the host is picked',
  hosts: 'Hosts',
  priority: 'Priority',
}
const baseKey = (k: string) => (k.startsWith('hosts.') ? 'hosts' : k)
const labelOf = (k: string) => __(LABELS[baseKey(k)] || 'Rule name')
const fieldId = (k: string) => 'rf-field-' + baseKey(k)

const FOCUS: Record<string, string> = {
  title: '[data-testid="rf-title"]',
  event_types: '[data-testid="rf-event-types"] [role="checkbox"]',
  question_key: '[data-testid="rf-question"]',
  answer_values: '[data-testid="rf-answers"] [role="checkbox"], [data-testid="rf-answers-text"]',
  days: '[data-testid="rf-days"] button',
  rule: '[data-testid="rf-method"] button',
  hosts: '[data-testid="rf-host-add"]:is(input, button), [data-testid="rf-host-add"] button, [data-testid="rf-event-types"] [role="checkbox"]',
  priority: '[data-testid="rf-priority"]',
}
const root = ref<HTMLElement | null>(null)
const editorEl = () => root.value
function focusKey(k: string) {
  const sel = k.startsWith('hosts.') ? `[data-testid="rf-host-remove-${k.slice(6)}"]` : FOCUS[k] || FOCUS.title
  editorEl()?.querySelector<HTMLElement>(sel)?.focus()
}
const summaryEl = ref<HTMLElement | null>(null)
async function focusAfterFailure() {
  await nextTick()
  if (showSummary.value) summaryEl.value?.focus()
  else if (errorKeys.value.length) focusKey(errorKeys.value[0])
}

// -- focus on open: New goes to Rule name, Edit to the h1 (the sentence is read next) --
const heading = ref<HTMLElement | null>(null)
function focusFirst() {
  if (isNew.value) {
    const el = editorEl()?.querySelector<HTMLElement>('[data-testid="rf-title"]')
    if (el) return el.focus()
  }
  heading.value?.focus()
}
function focusFirstIfOutside() {
  nextTick(() => {
    const r = editorEl()
    const a = document.activeElement
    if (r && (!r.contains(a) || (isNew.value && a === heading.value))) focusFirst()
  })
}
let focusTimer: number | undefined
onMounted(() => {
  focusFirst()
  // The Settings dialog moves focus to its open section's link just after it mounts (a shared link opens both at
  // once): take it back once.
  focusTimer = window.setTimeout(() => {
    const a = document.activeElement
    if (!a || a === document.body || a.closest('[data-testid="settings-nav"]')) focusFirst()
  }, 120)
})

// -- save --
async function save() {
  if (saving.value) return
  notSaved.value = ''
  const errs = validate(opts.value, form.value, props.rule)
  submitted.value = errs
  if (Object.keys(errs).length) {
    attempted.value = true
    focusAfterFailure()
    return
  }
  if (connection.offline) return
  saving.value = true
  try {
    const values = payload(opts.value, form.value, props.rule)
    const saved = form.value.name
      ? await changeRule.submit({ doctype: RULE, name: form.value.name, fieldname: values })
      : await insertRule.submit({ doc: { doctype: RULE, ...values } })
    initial.value = snapshot(form.value)
    emit('saved', { name: saved?.name || form.value.name || '' })
    goList()
  } catch (e) {
    const err = e as { data?: { fields?: unknown }; messages?: string[] } | null
    const fields = err?.data?.fields
    const mapped: Record<string, string> = {}
    const fallback = __('Check this answer and try again.')
    if (Array.isArray(fields)) {
      for (const k of fields) if (k) mapped[String(k)] = (Array.isArray(err?.messages) && err!.messages[0]) || fallback
    } else if (fields && typeof fields === 'object') {
      for (const [k, v] of Object.entries(fields as Record<string, unknown>)) mapped[k] = Array.isArray(v) ? v.join(' ') : v ? String(v) : fallback
    }
    if (Object.keys(mapped).length) {
      submitted.value = mapped
      attempted.value = true
      focusAfterFailure()
    } else {
      notSaved.value = __('Not saved. {0}', [errorMessage(e)])
    }
  } finally {
    saving.value = false
  }
}
// Enter in Priority saves, as in Rule name. The number field takes Enter to commit what was typed, so the save waits
// for that commit.
function submitFromPriority(e: KeyboardEvent) {
  if (e.isComposing) return
  e.preventDefault()
  nextTick(save)
}

// -- leaving: back to the list, asking first when something changed --
let leaving = false
const discardOpen = ref(false)
let pending: RouteLocationRaw | null = null
function listLocation(): RouteLocationRaw {
  const { rule: _r, ...query } = route.query
  return { path: route.path, query }
}
/** To the list: back through history when the list is the entry before, else in place. */
function navigate(to: RouteLocationRaw) {
  leaving = true
  const target = router.resolve(to).fullPath
  const back = (window.history.state as { back?: string } | null)?.back
  if (back && back === target) router.back()
  else router.replace(to)
}
function goList() {
  navigate(listLocation())
}
function requestLeave() {
  if (saving.value) return
  if (dirty.value) {
    pending = listLocation()
    discardOpen.value = true
  } else goList()
}
function discard() {
  const to = pending || listLocation()
  pending = null
  discardOpen.value = false
  navigate(to)
}
function keepEditing() {
  pending = null
}
// Another Settings section, closing Settings (Escape, its Close button) and the browser's Back all change the address:
// the guard asks first. The question's answer redoes the navigation (back through history when that is where it went).
const removeGuard = router.beforeEach((to, from) => {
  if (leaving || !dirty.value) return true
  const leaves = to.path !== from.path || to.query.settings !== from.query.settings || to.query.rule !== from.query.rule
  if (!leaves) return true
  pending = to.fullPath
  discardOpen.value = true
  return false
})
function onBeforeUnload(e: BeforeUnloadEvent) {
  if (!dirty.value || leaving) return
  e.preventDefault()
  e.returnValue = ''
}
window.addEventListener('beforeunload', onBeforeUnload)

// -- the pinned bar: outside the scrolling pane when Settings gives it a place; the pane keeps its height as
// scroll-padding-bottom (a focused field never ends up under it, the phone keyboard included) --
const footTarget = ref<HTMLElement | null>(document.getElementById('settings-pane-foot'))
const bar = ref<HTMLElement | null>(null)
let paneEl: HTMLElement | null = null
let ro: ResizeObserver | undefined
onMounted(() => {
  paneEl = root.value?.closest<HTMLElement>('[data-testid="settings-pane"]') || null
  const set = () => {
    if (paneEl && bar.value) paneEl.style.scrollPaddingBottom = `calc(${bar.value.offsetHeight}px + var(--space-md))`
  }
  set()
  ro = new ResizeObserver(set)
  if (bar.value) ro.observe(bar.value)
})
onBeforeUnmount(() => {
  removeGuard()
  window.removeEventListener('beforeunload', onBeforeUnload)
  window.clearTimeout(focusTimer)
  ro?.disconnect()
  if (paneEl) paneEl.style.scrollPaddingBottom = ''
})

loadOptions()

// The column headings: 40 px above, 8 px below (review 9, gate 71).
const H2 = 'text-md font-semibold text-ink'
const LABEL = 'text-sm font-medium text-ink'
const ERR = 'flex items-start gap-1.5 text-sm font-medium text-danger'
</script>

<template>
  <div ref="root" class="-mb-6 md:-mt-9" data-testid="rule-editor">
    <UiButton
      variant="quiet"
      size="sm"
      icon="lucide-chevron-left"
      class="-ms-3"
      :label="__('Assignment rules')"
      :aria-label="__('Back to {0}', [__('Assignment rules')])"
      data-testid="rule-back"
      @click="requestLeave"
    />
    <h1 ref="heading" tabindex="-1" class="mt-1 text-xl font-semibold text-ink outline-none [overflow-wrap:anywhere]" data-testid="rule-editor-title">
      {{ isNew ? __('New rule') : rule?.title }}
    </h1>
    <p id="rule-sentence" class="mt-1.5 min-h-[3lh] max-w-[65ch] text-sm text-ink lg:min-h-[2lh]" data-testid="rule-sentence">{{ sentence }}</p>

    <UiDataState :state="optState" :label="__('The rule form')" :heading-level="2" :rows="4" @retry="loadOptions">
      <template #error>
        <div role="alert" class="max-w-[30rem] py-2" data-testid="rf-options-error">
          <h2 :class="H2">{{ __('The rule form did not load') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('Check your connection, then try again.') }}</p>
          <UiButton class="mt-4" :label="__('Try again')" data-testid="rf-retry" @click="loadOptions" />
        </div>
      </template>
      <template #offline>
        <div class="max-w-[30rem] py-2" data-testid="rf-options-offline">
          <h2 :class="H2">{{ __('You are offline') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('This page needs a connection to load. It loads when you are back online.') }}</p>
          <UiButton class="mt-4" :label="__('Try again')" data-testid="rf-retry" @click="loadOptions" />
        </div>
      </template>

      <p v-if="staleTitles.length" class="mt-3 text-sm text-ink-2" data-testid="rf-stale-note">
        {{ plural(staleTitles.length, '{0} is no longer round robin. Untick it, then save.', '{0} are no longer round robin. Untick them, then save.', typesText(staleTitles)) }}
      </p>

      <UiForm :summary="false" autocomplete="off" class="mt-2 border-t border-line pt-3" data-testid="rf-form" @submit="save" @invalid="save">
        <div
          v-if="showSummary"
          ref="summaryEl"
          tabindex="-1"
          aria-labelledby="rf-error-summary-title"
          class="mb-4 rounded-control bg-danger-soft p-4 text-sm text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
          data-testid="rf-error-summary"
        >
          <div role="alert">
            <p id="rf-error-summary-title" class="font-semibold text-danger">{{ __('Not saved: {0} fields need a change', [errorKeys.length]) }}</p>
            <ul class="mt-2 flex flex-col gap-1">
              <li v-for="k in errorKeys" :key="k">
                <UiLink :href="'#' + fieldId(k)" tone="ink" standalone @click.prevent="focusKey(k)">{{ __('{0}: {1}', [labelOf(k), errors[k]]) }}</UiLink>
              </li>
            </ul>
          </div>
        </div>

        <div class="grid gap-x-10 lg:grid-cols-2">
          <UiInput
            id="rf-field-title"
            v-model="form.title"
            name="title"
            maxlength="140"
            autocomplete="off"
            :label="__('Rule name')"
            :error="errors.title"
            data-testid="rf-title"
          />
        </div>

        <!-- Two plain columns from 1024 px: which bookings | who gets the meeting. No panel inside the Settings panel. -->
        <div class="grid gap-x-10 lg:grid-cols-2">
          <section class="flex min-w-0 flex-col gap-2.5" aria-labelledby="rf-group-which">
            <h2 id="rf-group-which" class="-mb-0.5 mt-8" :class="H2">{{ __('Which bookings') }}</h2>

            <p v-if="teams.length === 1" class="text-sm text-ink" data-testid="rf-team">
              <span :class="LABEL">{{ __('Team') }}</span> <span class="ms-1.5">{{ teams[0].title }}</span>
            </p>
            <UiSelect
              v-else-if="teams.length > 1"
              id="rf-field-team"
              :model-value="team"
              :options="teamOptions"
              :label="__('Team')"
              :disabled="saving"
              data-testid="rf-team"
              @update:model-value="onTeam"
            />

            <div id="rf-field-event_types" class="flex min-w-0 flex-col gap-1.5">
              <div class="flex min-h-8 items-center justify-between gap-3">
                <span id="rf-event-types-label" :class="LABEL">{{ __('Event types') }}</span>
                <UiButton
                  v-if="visibleNames.length > 1"
                  variant="quiet"
                  size="sm"
                  class="-me-3"
                  :label="allTicked ? __('Clear all') : __('Select all')"
                  :disabled="saving"
                  data-testid="rf-et-all"
                  @click="selectAll"
                />
              </div>
              <div
                role="group"
                aria-labelledby="rf-event-types-label"
                :aria-describedby="errors.event_types ? 'rf-event-types-err' : undefined"
                class="flex flex-col gap-1.5"
                data-testid="rf-event-types"
              >
                <template v-for="g in typeGroups" :key="g.title">
                  <p v-if="g.title" class="pt-1 text-xs font-medium text-ink-2">{{ g.title }}</p>
                  <UiCheckbox
                    v-for="t in g.rows"
                    :id="'rf-et-cb-' + t.name"
                    :key="t.name"
                    :model-value="isTicked(t.name)"
                    :disabled="saving"
                    :data-testid="'rf-et-' + t.name"
                    @update:model-value="(v: boolean | 'indeterminate') => toggleType(t.name, v)"
                    >{{ t.title }}<span v-if="t.note" class="font-normal text-ink-2">{{ t.note }}</span></UiCheckbox
                  >
                </template>
                <UiCheckbox
                  v-for="t in extraRows"
                  :id="'rf-et-cb-' + t.name"
                  :key="t.name"
                  :model-value="isTicked(t.name)"
                  :disabled="saving"
                  :data-testid="'rf-et-' + t.name"
                  @update:model-value="(v: boolean | 'indeterminate') => toggleType(t.name, v)"
                  >{{ t.title }}<span class="font-normal text-ink-2">{{ t.note }}</span></UiCheckbox
                >
                <p v-if="!visibleNames.length && !extraRows.length" class="text-sm text-ink-2" data-testid="rf-event-types-none">
                  {{ __('This team has no round robin event type.') }}
                </p>
              </div>
              <p v-if="errors.event_types" id="rf-event-types-err" :class="ERR" data-testid="rf-event-types-error">
                <span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                ><span><span class="sr-only">{{ __('Error:') + ' ' }}</span>{{ errors.event_types }}</span>
              </p>
            </div>

            <div class="relative mt-1">
              <span class="absolute end-0 top-0 text-sm text-ink-2">{{ __('Optional') }}</span>
              <UiSelect
                id="rf-field-question_key"
                :model-value="form.question_key"
                :options="questionOptions"
                :label="__('Invitee\'s answer')"
                :help="questionHelp"
                :disabled="questionDisabled || saving"
                :error="errors.question_key"
                data-testid="rf-question"
                @update:model-value="onQuestion"
              />
            </div>

            <template v-if="question">
              <fieldset
                v-if="isChoice(question)"
                id="rf-field-answer_values"
                class="m-0 min-w-0 border-0 p-0"
                :aria-describedby="errors.answer_values ? 'rf-answers-err rf-empty-answer-note' : 'rf-empty-answer-note'"
                data-testid="rf-answers"
              >
                <legend class="float-start me-4 py-0.5 text-sm font-medium leading-5 text-ink">
                  {{ question.type === 'checkboxes' ? __('Answer includes') : __('Answer is') }}
                </legend>
                <div class="flex flex-wrap gap-x-5 gap-y-1.5">
                  <UiCheckbox
                    v-for="(c, i) in answerChoices"
                    :key="c.value"
                    :model-value="isAnswer(c.value)"
                    :label="c.label"
                    :disabled="saving"
                    :data-testid="'rf-answer-' + i"
                    @update:model-value="(v: boolean | 'indeterminate') => toggleAnswer(c.value, v)"
                  />
                </div>
                <p v-if="errors.answer_values" id="rf-answers-err" class="mt-1.5" :class="ERR" data-testid="rf-answers-error">
                  <span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                  ><span><span class="sr-only">{{ __('Error:') + ' ' }}</span>{{ errors.answer_values }}</span>
                </p>
              </fieldset>
              <UiTextarea
                v-else
                id="rf-field-answer_values"
                v-model="form.answers_text"
                name="answer_values"
                :rows="3"
                :label="__('Answer is')"
                :help="__('One answer per line. Capital letters and spaces at the ends do not matter.')"
                :error="errors.answer_values"
                data-testid="rf-answers-text"
              />
              <p id="rf-empty-answer-note" class="-mt-1.5 text-sm text-ink-2" data-testid="rf-empty-answer-note">
                {{ __('A booking with no answer to this question does not fit.') }}
              </p>
            </template>

            <div id="rf-field-days" class="relative mt-1 flex min-w-0 flex-col gap-1.5">
              <div class="flex items-center justify-between gap-3">
                <span id="rf-days-label" :class="LABEL">{{ __('Days') }}</span>
                <span class="text-sm text-ink-2">{{ __('Optional') }}</span>
              </div>
              <UiToggleGroup
                :model-value="form.days"
                type="multiple"
                variant="buttons"
                :options="dayOptions"
                :label="__('Days')"
                :disabled="saving"
                class="!gap-1.5 max-sm:grid max-sm:grid-cols-7 max-sm:!gap-1 max-sm:[&>button]:px-0"
                :aria-describedby="errors.days ? 'rf-days-help rf-days-err' : 'rf-days-help'"
                data-testid="rf-days"
                @update:model-value="onDays"
              >
                <template #item="{ option }">
                  <span aria-hidden="true">{{ option.label }}</span><span class="sr-only">{{ longDay(option.value) }}</span>
                </template>
              </UiToggleGroup>
              <p id="rf-days-help" class="text-sm text-ink-2">{{ daysHelp }}</p>
              <p v-if="errors.days" id="rf-days-err" :class="ERR" data-testid="rf-days-error">
                <span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                ><span><span class="sr-only">{{ __('Error:') + ' ' }}</span>{{ errors.days }}</span>
              </p>
            </div>
          </section>

          <section class="flex min-w-0 flex-col gap-2.5" aria-labelledby="rf-group-who">
            <h2 id="rf-group-who" class="-mb-0.5 mt-8" :class="H2">{{ __('Who gets the meeting') }}</h2>

            <div id="rf-field-rule" class="flex min-w-0 flex-col items-start gap-1.5">
              <span id="rf-method-label" :class="LABEL">{{ __('How the host is picked') }}</span>
              <UiToggleGroup
                :model-value="form.rule"
                :options="methodOptions"
                :label="__('How the host is picked')"
                :disabled="saving"
                aria-describedby="rf-method-help"
                data-testid="rf-method"
                @update:model-value="(v: string | string[]) => (form.rule = v === 'Load Balancing' ? 'Load Balancing' : 'Round Robin')"
              />
              <p id="rf-method-help" class="text-sm text-ink-2" data-testid="rf-method-help">{{ methodHelp }}</p>
            </div>

            <div id="rf-field-hosts-group" class="flex min-w-0 flex-col gap-1.5" data-testid="rf-hosts">
              <span :class="LABEL">{{ __('Hosts') }}</span>
              <UiOrderedList
                v-model="form.hosts"
                item-key="host"
                item-label="display_name"
                :label="__('Hosts')"
                testid="rf-host"
                numbered
                :disabled="saving"
                @empty="focusAdd"
              >
                <template #below="{ index }">
                  <p v-if="errors['hosts.' + index]" class="pb-2" :class="ERR" :data-testid="'rf-host-error-' + index">
                    <span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                    ><span><span class="sr-only">{{ __('Error:') + ' ' }}</span>{{ errors['hosts.' + index] }}</span>
                  </p>
                </template>
                <template #empty>
                  <p class="text-sm text-ink-2" data-testid="rf-hosts-empty">{{ __('No hosts yet.') }}</p>
                </template>
              </UiOrderedList>
              <p v-if="lastHostLine" class="text-sm text-ink-2" data-testid="rf-last-host">{{ lastHostLine }}</p>

              <p v-if="!checked.length" class="text-sm text-ink-2" data-testid="rf-host-add-help">{{ __('Choose an event type first.') }}</p>
              <template v-else-if="quickAdd">
                <div
                  v-if="remaining.length"
                  id="rf-field-hosts"
                  role="group"
                  :aria-label="__('Add a host')"
                  class="flex flex-wrap items-center gap-2 pt-1"
                  data-testid="rf-host-add"
                >
                  <span class="text-sm text-ink-2" aria-hidden="true">{{ __('Add') }}</span>
                  <UiButton
                    v-for="h in remaining"
                    :key="h.host"
                    size="sm"
                    icon="lucide-plus"
                    :label="h.display_name || h.host"
                    :aria-label="__('Add {0}', [h.display_name || h.host])"
                    :disabled="saving"
                    :data-testid="'rf-host-add-' + h.host"
                    @click="addHost(h.host)"
                  />
                </div>
                <p v-else class="text-sm text-ink-2" data-testid="rf-host-add-done">{{ __('Every rotating host of these event types is in the list.') }}</p>
                <p v-if="errors.hosts" :class="ERR" data-testid="rf-host-add-error">
                  <span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                  ><span><span class="sr-only">{{ __('Error:') + ' ' }}</span>{{ errors.hosts }}</span>
                </p>
              </template>
              <UiCombobox
                v-else
                id="rf-field-hosts"
                :model-value="null"
                :options="addOptions"
                :label="__('Add a host')"
                :placeholder="__('Search by name')"
                :empty-text="addOptions.length ? undefined : __('Every rotating host of these event types is in the list.')"
                :clearable="false"
                open-on-click
                :disabled="saving"
                :error="errors.hosts"
                data-testid="rf-host-add"
                @update:model-value="addHost"
              />
            </div>

            <!-- Priority last, on one line: the word, the number, what it means. The field keeps "Priority" as its own
                 (hidden) label; its error line may run wider than the number box. -->
            <div class="mt-1.5 flex items-start gap-3">
              <span class="pt-2 text-sm font-medium text-ink" aria-hidden="true">{{ __('Priority') }}</span>
              <div class="w-20 shrink-0 [&_[data-testid=rf-priority-error]]:w-max [&_[data-testid=rf-priority-error]]:max-w-[18rem]">
                <UiNumberField
                  id="rf-field-priority"
                  v-model="form.priority"
                  name="priority"
                  :min="PRIORITY_MIN"
                  :max="PRIORITY_MAX"
                  :step="1"
                  :buttons="false"
                  :label="__('Priority')"
                  hide-label
                  :error="errors.priority"
                  :aria-describedby="errors.priority ? undefined : 'rf-priority-help'"
                  data-testid="rf-priority"
                  @keydown.enter="submitFromPriority"
                />
              </div>
              <p id="rf-priority-help" class="min-w-0 pt-2 text-sm text-ink-2">{{ __('Highest wins when several rules fit.') }}</p>
            </div>
          </section>
        </div>
      </UiForm>
    </UiDataState>

    <Teleport :to="footTarget || 'body'" :disabled="!footTarget" defer>
      <div
        ref="bar"
        class="border-t border-line bg-paper-2"
        :class="footTarget ? '' : 'sticky bottom-0 z-[1] -mx-4 mt-6 md:-mx-8'"
        data-testid="rf-actions"
      >
        <div class="mx-auto flex w-full max-w-4xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 md:px-8">
          <p v-if="notSaved" role="alert" class="w-full text-sm font-medium text-danger sm:me-auto sm:w-auto" data-testid="rf-not-saved">{{ notSaved }}</p>
          <p v-else-if="connection.offline" class="w-full text-sm text-ink-2 sm:me-auto sm:w-auto" data-testid="rf-offline">
            {{ __('You are offline. Your rule is kept on this page; save when you are back online.') }}
          </p>
          <div class="flex w-full gap-2 sm:ms-auto sm:w-auto">
            <UiButton :label="__('Cancel')" :disabled="saving" data-testid="rf-cancel" @click="requestLeave" />
            <UiButton
              variant="primary"
              :label="isNew ? __('Create rule') : __('Save rule')"
              :loading="saving"
              :disabled="connection.offline || optState !== 'ready'"
              aria-describedby="rule-sentence"
              class="flex-1 sm:flex-none"
              data-testid="rf-save"
              @click="save"
            />
          </div>
        </div>
      </div>
    </Teleport>

    <UiAlertDialog
      v-model:open="discardOpen"
      :title="__('Discard your changes?')"
      :description="__('Your changes to this rule are lost.')"
      :confirm-label="__('Discard changes')"
      :cancel-label="__('Keep editing')"
      confirm-testid="rf-discard-confirm"
      cancel-testid="rf-discard-keep"
      data-testid="rf-discard-dialog"
      @confirm="discard"
      @cancel="keepEditing"
    />

    <UiAlertDialog
      v-model:open="teamAskOpen"
      :title="__('Change team?')"
      :description="teamAskText"
      :confirm-label="__('Change team')"
      :cancel-label="__('Keep {0}', [team === SEVERAL ? __('Several teams') : teamTitle(team)])"
      tone="primary"
      confirm-testid="rf-team-confirm"
      cancel-testid="rf-team-keep"
      data-testid="rf-team-dialog"
      @confirm="confirmTeam"
    />
  </div>
</template>
