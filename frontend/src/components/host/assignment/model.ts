// The assignment rule form: types of the admin API (docs/assignment-rules/41-api.md), the form state, what the dialog
// may offer for the chosen event types, the checks of 44-ux.md §2.2 (same words as the server) and the save body.
// Pure functions, so the dialog stays thin and every rule is tested in __tests__/model.vitest.ts.
import { __ } from '@/i18n'
import { WEEKDAYS, type AssignMethod } from './summary'

export interface RuleHost {
  host: string
  display_name: string
  /** The host's picture URL (admin API sends it; '' when none). UiOrderedList shows it in place of initials. */
  photo?: string
}
export interface RuleEventTypeRef {
  name: string
  title: string
  kind?: string
  is_active?: number | boolean
}
/** One row of admin.list_assignment_rules. */
export interface RuleRow {
  name: string
  title: string
  enabled: number | boolean
  priority: number
  rule: AssignMethod | string
  event_types: RuleEventTypeRef[]
  question_key: string
  question_label: string
  question_type: string
  answer_values: string[]
  days: string[]
  hosts: RuleHost[]
  last_host: string
  last_host_name: string
}
export interface RuleQuestion {
  key: string
  label: string
  type: string
  options: string[]
}
export interface OptionEventType {
  name: string
  title: string
  team?: string
  team_title?: string
  is_active?: number | boolean
  assignment_method?: string
  questions: RuleQuestion[]
  hosts: RuleHost[]
}
/** admin.get_assignment_rule_options */
export interface RuleOptions {
  time_zone?: string
  methods?: string[]
  days?: string[]
  priority_min?: number
  priority_max?: number
  event_types: OptionEventType[]
}

export interface RuleForm {
  name?: string
  title: string
  rule: AssignMethod
  priority: number | null
  event_types: string[]
  question_key: string
  /** The chosen answers of a choice question. */
  answer_values: string[]
  /** The answers of a text question, one per line. */
  answers_text: string
  days: string[]
  hosts: RuleHost[]
}

export const CHOICE_TYPES = ['dropdown', 'radio', 'checkboxes']
export const PRIORITY_MIN = 0
export const PRIORITY_MAX = 999

export const isChoice = (q: RuleQuestion | null | undefined) => !!q && CHOICE_TYPES.includes(q.type)

export function formFromRule(rule: RuleRow | null | undefined): RuleForm {
  if (!rule) {
    return { title: '', rule: 'Round Robin', priority: 0, event_types: [], question_key: '', answer_values: [], answers_text: '', days: [], hosts: [] }
  }
  const choice = CHOICE_TYPES.includes(rule.question_type)
  const values = [...(rule.answer_values || [])]
  return {
    name: rule.name,
    title: rule.title || '',
    rule: rule.rule === 'Load Balancing' ? 'Load Balancing' : 'Round Robin',
    priority: Number.isFinite(Number(rule.priority)) ? Number(rule.priority) : 0,
    event_types: (rule.event_types || []).map((e) => e.name),
    question_key: rule.question_key || '',
    answer_values: rule.question_key && choice ? values : [],
    answers_text: rule.question_key && !choice ? values.join('\n') : '',
    days: WEEKDAYS.filter((d) => (rule.days || []).includes(d)),
    hosts: (rule.hosts || []).map((h) => ({ host: h.host, display_name: h.display_name || h.host, ...(h.photo ? { photo: h.photo } : {}) })),
  }
}

/** A comparable copy of the form, to tell whether anything changed. */
export function snapshot(form: RuleForm): string {
  return JSON.stringify({
    title: form.title,
    rule: form.rule,
    priority: form.priority,
    event_types: form.event_types,
    question_key: form.question_key,
    answer_values: form.answer_values,
    answers_text: form.answers_text,
    days: WEEKDAYS.filter((d) => form.days.includes(d)),
    hosts: form.hosts.map((h) => h.host),
  })
}

/** The checked event types that the options know (round robin), in the order they were checked. */
export function checkedTypes(opts: RuleOptions | null | undefined, form: RuleForm): OptionEventType[] {
  const by = new Map((opts?.event_types || []).map((e) => [e.name, e]))
  return form.event_types.map((n) => by.get(n)).filter((e): e is OptionEventType => !!e)
}

/** Checked event types the options do not list: no longer round robin, or gone. */
export function staleTypes(opts: RuleOptions | null | undefined, form: RuleForm): string[] {
  if (!opts) return []
  const known = new Set(opts.event_types.map((e) => e.name))
  return form.event_types.filter((n) => !known.has(n))
}

/** The booking questions on every checked event type, by label; label, type and choices from the first checked one. */
export function sharedQuestions(opts: RuleOptions | null | undefined, form: RuleForm): RuleQuestion[] {
  const ets = checkedTypes(opts, form)
  if (!ets.length) return []
  return ets[0].questions
    .filter((q) => ets.every((e) => e.questions.some((x) => x.key === q.key)))
    .slice()
    .sort((a, b) => a.label.localeCompare(b.label))
}

/** The question the form points at, even when it is no longer shared (so its value and its error can show). */
export function pickedQuestion(opts: RuleOptions | null | undefined, form: RuleForm, rule?: RuleRow | null): RuleQuestion | null {
  const key = form.question_key
  if (!key) return null
  const shared = sharedQuestions(opts, form).find((q) => q.key === key)
  if (shared) return shared
  for (const e of [...checkedTypes(opts, form), ...(opts?.event_types || [])]) {
    const q = e.questions.find((x) => x.key === key)
    if (q) return q
  }
  if (rule && rule.question_key === key) return { key, label: rule.question_label || key, type: rule.question_type, options: [] }
  return { key, label: key, type: 'short text', options: [] }
}

/** The rotating hosts of the checked event types, each once, in event type order then table order. */
export function hostChoices(opts: RuleOptions | null | undefined, form: RuleForm): RuleHost[] {
  const out: RuleHost[] = []
  const seen = new Set<string>()
  for (const e of checkedTypes(opts, form)) {
    for (const h of e.hosts || []) {
      if (seen.has(h.host)) continue
      seen.add(h.host)
      out.push(h)
    }
  }
  return out
}

/** The answer lines of a text question: trimmed, empty lines dropped, repeats (any case) dropped. */
export function answerLines(text: string): string[] {
  const out: string[] = []
  const seen = new Set<string>()
  for (const line of (text || '').split('\n')) {
    const v = line.trim()
    if (!v || seen.has(v.toLowerCase())) continue
    seen.add(v.toLowerCase())
    out.push(v)
  }
  return out
}

/** Titles of the event types named in the form that the options no longer list (from the rule being edited). */
function titleOf(name: string, rule?: RuleRow | null): string {
  return rule?.event_types.find((e) => e.name === name)?.title || name
}

/**
 * Problems a change of event types creates (44-ux §2.2: changing the event types never drops input silently): a picked
 * question that is not on every checked type, a host who does not rotate on any checked type. The editor shows them
 * once the admin changed the event types or tried to save, never on open (Option C review 4: nothing red on open).
 */
export function liveErrors(opts: RuleOptions | null | undefined, form: RuleForm): Record<string, string> {
  const out: Record<string, string> = {}
  if (!opts) return out
  const known = checkedTypes(opts, form)
  if (form.question_key && known.length && !sharedQuestions(opts, form).some((q) => q.key === form.question_key)) {
    out.question_key = __('This question is not on every chosen event type.')
  }
  if (known.length) {
    const ok = new Set(hostChoices(opts, form).map((h) => h.host))
    form.hosts.forEach((h, i) => {
      if (!ok.has(h.host)) {
        out['hosts.' + i] = __('{0} is not a rotating host on the chosen event types. Remove them, or choose an event type they rotate on.', [
          h.display_name || h.host,
        ])
      }
    })
  }
  return out
}

/** Every check of 44-ux §2.2, run on Save. Keys match the server's field keys. */
export function validate(opts: RuleOptions | null | undefined, form: RuleForm, rule?: RuleRow | null): Record<string, string> {
  const out: Record<string, string> = {}
  if (!form.title.trim()) out.title = __('Give the rule a name.')
  if (!form.event_types.length) out.event_types = __('Choose at least one event type.')
  const q = pickedQuestion(opts, form, rule)
  if (q) {
    if (isChoice(q) && !form.answer_values.length) out.answer_values = __('Choose at least one answer.')
    if (!isChoice(q) && !answerLines(form.answers_text).length) out.answer_values = __('Enter at least one answer.')
  }
  if (!form.hosts.length) out.hosts = __('Add at least one host.')
  const p = form.priority
  if (p === null || p === undefined || !Number.isInteger(p) || p < PRIORITY_MIN || p > PRIORITY_MAX) {
    out.priority = __('Enter a whole number from 0 to 999.')
  }
  // A ticked type that is no longer round robin: a calm line on open, the server's words only on Save (review 4).
  const stale = staleTypes(opts, form)
  if (stale.length && !out.event_types) out.event_types = __('{0} is not a round robin event type any more. Remove it.', [titleOf(stale[0], rule)])
  return { ...out, ...liveErrors(opts, form) }
}

/** The order errors are read and focused in: the field order of the dialog. */
export const FIELD_ORDER = ['title', 'team', 'event_types', 'question_key', 'answer_values', 'days', 'rule', 'hosts', 'priority']

export function errorKeysInOrder(errors: Record<string, string>): string[] {
  const rank = (k: string) => {
    const base = k.startsWith('hosts.') ? 'hosts' : k
    const i = FIELD_ORDER.indexOf(base)
    const sub = k.startsWith('hosts.') ? 1 + Number(k.slice(6)) : 0
    return (i < 0 ? FIELD_ORDER.length : i) * 1000 + sub
  }
  return Object.keys(errors)
    .filter((k) => errors[k])
    .sort((a, b) => rank(a) - rank(b))
}

/** The Scheduler Assignment Rule fields the dialog sets, saved through frappe.client: the child tables in order
 * (the hosts' order is the turn order), one answer per line. */
export function payload(opts: RuleOptions | null | undefined, form: RuleForm, rule?: RuleRow | null): Record<string, unknown> {
  const q = pickedQuestion(opts, form, rule)
  const answers = q ? (isChoice(q) ? [...form.answer_values] : answerLines(form.answers_text)) : []
  return {
    title: form.title.trim(),
    rule: form.rule,
    priority: form.priority,
    event_types: form.event_types.map((event_type) => ({ event_type })),
    question_key: q ? q.key : '',
    answer_values: answers.join('\n'),
    days: WEEKDAYS.filter((d) => form.days.includes(d)).map((day) => ({ day })),
    hosts: form.hosts.map((h) => ({ host: h.host })),
  }
}

// ---- Teams (Option C: team first) ----

/** The Team value that stands for a rule spanning several teams. */
export const SEVERAL = '*several*'

export interface TeamGroup {
  /** The team's docname ('' when an event type has none). */
  id: string
  title: string
  /** Its round robin event types, in the options' order (title order). */
  types: OptionEventType[]
}

/** The teams that have a round robin event type, by title. */
export function teamsOf(opts: RuleOptions | null | undefined): TeamGroup[] {
  const by = new Map<string, TeamGroup>()
  for (const e of opts?.event_types || []) {
    const id = e.team || ''
    let g = by.get(id)
    if (!g) by.set(id, (g = { id, title: e.team_title || e.team || '', types: [] }))
    g.types.push(e)
  }
  return [...by.values()].sort((a, b) => a.title.localeCompare(b.title))
}

/** The Team value for a set of event types: their one team, SEVERAL when they span teams, null when none is known. */
export function teamOfTypes(opts: RuleOptions | null | undefined, names: string[]): string | null {
  const by = new Map((opts?.event_types || []).map((e) => [e.name, e.team || '']))
  const teams = new Set(names.filter((n) => by.has(n)).map((n) => by.get(n)!))
  if (!teams.size) return null
  return teams.size === 1 ? [...teams][0] : SEVERAL
}

/** The round robin event types the Team value shows: the team's, or every one for SEVERAL. */
export function typesOfTeam(opts: RuleOptions | null | undefined, team: string | null): OptionEventType[] {
  if (team === SEVERAL) return [...(opts?.event_types || [])]
  return teamsOf(opts).find((t) => t.id === team)?.types || []
}

export const isActiveType = (e: { is_active?: number | boolean }) =>
  e.is_active === undefined || e.is_active === null || e.is_active === true || Number(e.is_active) === 1

// ---- The list, grouped by team ----

export interface RuleGroup {
  /** The team's docname, or 'several', 'unused', 'all'. */
  key: string
  kind: 'team' | 'several' | 'unused' | 'all'
  title: string
  /** The team's round robin event types today (team groups only). */
  types: string[]
  rules: RuleRow[]
}

/**
 * Rules grouped the way the owner thinks: a team heading with the rules whose event types are that team's; a rule whose
 * event types span teams under "Several teams"; one whose event types are no longer round robin under "Not in use".
 * Teams without a rule show no group. Inside a group the rules keep the order the engine checks them. Without the
 * options (they did not load) the list is one group.
 */
export function groupRules(rules: RuleRow[], opts: RuleOptions | null | undefined): RuleGroup[] {
  if (!opts) return rules.length ? [{ key: 'all', kind: 'all', title: '', types: [], rules: [...rules] }] : []
  const teams = teamsOf(opts)
  const byTeam = new Map<string, RuleRow[]>()
  const several: RuleRow[] = []
  const unused: RuleRow[] = []
  for (const r of rules) {
    const t = teamOfTypes(
      opts,
      (r.event_types || []).map((e) => e.name),
    )
    if (t === null) unused.push(r)
    else if (t === SEVERAL) several.push(r)
    else byTeam.set(t, [...(byTeam.get(t) || []), r])
  }
  const out: RuleGroup[] = []
  for (const t of teams) {
    const list = byTeam.get(t.id)
    if (list?.length) out.push({ key: t.id || 'team', kind: 'team', title: t.title, types: t.types.map((e) => e.title), rules: list })
  }
  if (several.length) out.push({ key: 'several', kind: 'several', title: __('Several teams'), types: [], rules: several })
  if (unused.length) out.push({ key: 'unused', kind: 'unused', title: __('Not in use'), types: [], rules: unused })
  return out
}
