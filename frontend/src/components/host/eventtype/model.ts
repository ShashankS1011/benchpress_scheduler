// Event type form model (plan 40 §2.3 field names). One place for: the shape the editor edits, normalising what the
// server sends (a few stub field names differ from the DocType), the payload sent back, client-side validation and the
// field -> tab map used to mark tabs that hold an error. No Vue here, so it is unit-tested directly.
import { __ } from '@/i18n'
// Every pickable colour lives in one data file (plan 40 §2.4, D-19); the editor and lib/templates.ts read it by key.
import swatchData from '../../../../../benchpress_scheduler/design/swatches.json'

export type Kind = 'One-on-one' | 'Group' | 'Collective' | 'Round robin'
export type LocationType = 'Jitsi' | 'Custom link' | 'Phone' | 'In person' | 'Google Meet'
export type QuestionType = 'short text' | 'long text' | 'email' | 'phone' | 'dropdown' | 'radio' | 'checkboxes' | 'checkbox'
export type TabKey = 'details' | 'limits' | 'location' | 'questions' | 'team' | 'share'

export interface QuestionRow {
  key: string
  label: string
  type: QuestionType
  required: boolean
  /** One option per line (the DocType stores a Small Text). */
  options: string
  /** True until saved: only then does the key follow the label. */
  isNew?: boolean
}
/** A team event type's host. The row order is the turn order of a round robin type (and its tie-break under Load
 * balancing). Priority and weight are gone (assignment rules, owner decision D-2): the server keeps the columns and
 * reads nothing from them, so the form neither shows nor sends them. */
export interface EventHostRow {
  host: string
  display_name: string
  role: 'Fixed' | 'Rotating'
  /** The host's picture for the list (DR1-08); display only, never sent back (toPayload sends host and role). */
  photo?: string
}
/** How a round robin type picks a host (assignment rules plan §3). Stored values; shown via methodLabel(). */
export type AssignmentMethod = 'Round Robin' | 'Load Balancing'
export const ASSIGNMENT_METHODS: AssignmentMethod[] = ['Round Robin', 'Load Balancing']
/** The stored method in sentence case for the screen (assignment rules 44-ux §0.1): "Round robin", "Load balancing". */
export function methodLabel(value: string): string {
  return value === 'Load Balancing' ? __('Load balancing') : value === 'Round Robin' ? __('Round robin') : value
}
/** The booking sheet's "Assigned by" value (44-ux §6) from host.get_booking `assigned_by`; '' when there is none. */
export function assignedByText(a: { rule?: string; deleted?: boolean; method?: string } | null | undefined): string {
  if (!a) return ''
  if (a.deleted) return a.rule ? __('Rule: {0} (deleted)', [a.rule]) : __('A rule that was deleted')
  if (a.rule) return __('Rule: {0}', [a.rule])
  return a.method ? methodLabel(a.method) : ''
}
export interface ReminderRow {
  minutes_before: number
  recipient: 'Invitee' | 'Host' | 'Both'
}

export interface EventTypeForm {
  name: string
  owner_kind: 'Host' | 'Team'
  team: string
  title: string
  slug: string
  /** Client only, never sent. True while the link address is the one derived from the title (a new event type, the
   * host has not typed in the link field). toPayload then leaves `slug` out, so the server picks a free one and a
   * repeated title gets "-2" instead of an error (30 G9). The editor sets it for a new form; editing the field clears it. */
  slug_auto: boolean
  description: string
  kind: Kind
  /** Round robin only: how the host is picked (the server ignores it for the other kinds). */
  assignment_method: AssignmentMethod
  duration_minutes: number
  color: string
  is_active: boolean
  is_secret: boolean
  requires_confirmation: boolean
  schedule: string
  buffer_before_min: number
  buffer_after_min: number
  min_notice_minutes: number
  window_days: number
  max_per_day: number
  max_per_week: number
  per_email_active_cap: number
  seats: number
  show_seats_left: boolean
  location_type: LocationType
  location_value: string
  fallback_location: 'None' | 'Jitsi'
  hosts: EventHostRow[]
  questions: QuestionRow[]
  reminders: ReminderRow[]
  // read-only, from the server
  route_key: string
  url: string
  owner_label: string
}

/** The Duration list; anything else is "Custom" with a number field. */
export const DURATION_PRESETS = [15, 30, 45, 60, 90, 120]
export const KINDS: Kind[] = ['One-on-one', 'Round robin', 'Collective', 'Group']
export const TEAM_KINDS: Kind[] = ['Round robin', 'Collective']
export const QUESTION_TYPES: QuestionType[] = ['short text', 'long text', 'email', 'phone', 'dropdown', 'radio', 'checkboxes', 'checkbox']
export const CHOICE_TYPES: QuestionType[] = ['dropdown', 'radio', 'checkboxes']
export const SLUG_RE = /^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$/
export const HEX_RE = /^#[0-9a-fA-F]{6}$/
/** Event type colours, from design/swatches.json `event_type`. Labels are English source strings: show them via __(). */
export const SWATCHES: { key: string; value: string; label: string }[] = swatchData.event_type.map((s) => ({ key: s.key, value: s.value.toUpperCase(), label: s.label }))

/** An event type colour by its swatches.json key ('indigo', 'teal' ...). An unknown key falls back to the first swatch. */
export function swatch(key: string): string {
  return (SWATCHES.find((s) => s.key === key) || SWATCHES[0]).value
}

/** "Enter a colour like <the first event type swatch>." (the example comes from swatches.json, not a literal). */
export const colourMessage = () => __('Enter a colour like {0}.', [SWATCHES[0].value])

export function blankForm(): EventTypeForm {
  return {
    name: '',
    owner_kind: 'Host',
    team: '',
    title: '',
    slug: '',
    slug_auto: false,
    description: '',
    kind: 'One-on-one',
    assignment_method: 'Round Robin',
    duration_minutes: 30,
    color: swatch('indigo'),
    is_active: true,
    is_secret: false,
    requires_confirmation: false,
    schedule: '',
    buffer_before_min: 0,
    buffer_after_min: 0,
    min_notice_minutes: 60,
    window_days: 30,
    max_per_day: 0,
    max_per_week: 0,
    per_email_active_cap: 3,
    seats: 10,
    show_seats_left: false,
    location_type: 'Jitsi',
    location_value: '',
    fallback_location: 'None',
    hosts: [],
    questions: [],
    reminders: [],
    route_key: '',
    url: '',
    owner_label: '',
  }
}

export function slugify(text: string, max = 50): string {
  return (text || '')
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, max)
    .replace(/-+$/g, '')
}

/** A question key from its label: lower snake case, unique among `taken`. Never "name" or "email" (always asked). */
export function questionKey(label: string, taken: string[]): string {
  let base = (label || 'question')
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40)
  if (!base || base === 'name' || base === 'email') base = 'q_' + (base || 'question')
  let key = base
  let i = 2
  while (taken.includes(key)) key = `${base}_${i++}`
  return key
}

const num = (v: any, d: number) => {
  const n = typeof v === 'string' && v.trim() === '' ? NaN : Number(v)
  return Number.isFinite(n) ? n : d
}
const flag = (v: any) => v === true || v === 1 || v === '1'

const QTYPE_ALIAS: Record<string, QuestionType> = {
  text: 'short text',
  'small text': 'long text',
  textarea: 'long text',
  select: 'dropdown',
  'yes or no': 'checkbox',
}
function qtype(v: any): QuestionType {
  const s = String(v || '').toLowerCase()
  if ((QUESTION_TYPES as string[]).includes(s)) return s as QuestionType
  return QTYPE_ALIAS[s] || 'short text'
}

/** Turn a server record into the editable form. Unknown keys are dropped, missing ones take the blank default. */
export function fromServer(rec: Record<string, any> | null | undefined): EventTypeForm {
  const r = rec || {}
  const b = blankForm()
  const pick = (...keys: string[]) => keys.map((k) => r[k]).find((v) => v !== undefined && v !== null)
  const options = (v: any) => (Array.isArray(v) ? v.join('\n') : String(v ?? ''))
  return {
    ...b,
    name: String(r.name || ''),
    owner_kind: r.owner_kind === 'Team' || r.team ? 'Team' : 'Host',
    team: String(r.team || ''),
    title: String(r.title || ''),
    slug: String(r.slug || ''),
    slug_auto: false,
    description: String(r.description || ''),
    kind: (KINDS as string[]).includes(r.kind) ? r.kind : b.kind,
    assignment_method: (ASSIGNMENT_METHODS as string[]).includes(r.assignment_method) ? r.assignment_method : b.assignment_method,
    duration_minutes: num(r.duration_minutes, b.duration_minutes),
    color: HEX_RE.test(r.color || '') ? String(r.color).toUpperCase() : b.color,
    is_active: r.is_active === undefined ? true : flag(r.is_active),
    is_secret: flag(r.is_secret),
    requires_confirmation: flag(r.requires_confirmation),
    schedule: String(r.schedule || ''),
    buffer_before_min: num(pick('buffer_before_min', 'buffer_before_minutes'), 0),
    buffer_after_min: num(pick('buffer_after_min', 'buffer_after_minutes'), 0),
    min_notice_minutes: num(pick('min_notice_minutes', 'minimum_notice_minutes'), b.min_notice_minutes),
    window_days: num(pick('window_days', 'max_days_ahead'), b.window_days),
    max_per_day: num(pick('max_per_day', 'daily_limit'), 0),
    max_per_week: num(pick('max_per_week', 'weekly_limit'), 0),
    per_email_active_cap: num(r.per_email_active_cap, b.per_email_active_cap),
    seats: num(r.seats, b.seats),
    show_seats_left: flag(r.show_seats_left),
    location_type: r.location_type || b.location_type,
    location_value: String(pick('location_value', 'location_text') ?? ''),
    fallback_location: r.fallback_location === 'Jitsi' ? 'Jitsi' : 'None',
    hosts: (r.hosts || []).map((h: any) => ({
      host: String(h.host || ''),
      display_name: String(h.display_name || h.host_name || h.host || ''),
      role: h.role === 'Fixed' ? 'Fixed' : 'Rotating',
      ...(h.photo ? { photo: String(h.photo) } : {}),
    })),
    questions: (r.questions || []).map((q: any) => ({
      key: String(q.key || ''),
      label: String(q.label || ''),
      type: qtype(q.type),
      required: flag(q.required),
      options: options(q.options),
    })),
    reminders: (r.reminders || []).map((m: any) => ({
      minutes_before: num(m.minutes_before, 60),
      recipient: ['Invitee', 'Host', 'Both'].includes(m.recipient) ? m.recipient : 'Invitee',
    })),
    route_key: String(r.route_key || ''),
    url: String(r.url || ''),
    owner_label: String(r.owner_label || ''),
  }
}

/** True when the save sends the link address: always for a saved event type, and for a new one only when the
 * host edited the link field (30 G9). Otherwise the server derives a free one from the title. */
export const sendsSlug = (f: EventTypeForm): boolean => !!f.name || !f.slug_auto

/** The event type's fields as the DocType names them (plan §2.3; checkboxes as 0/1; nothing display-only). The editor
 * inserts them with the owner, or sends them `withoutOwner` to change a saved one. */
export function toPayload(f: EventTypeForm): Record<string, any> {
  const team = f.owner_kind === 'Team'
  const out: Record<string, any> = {
    owner_kind: f.owner_kind,
    title: f.title.trim(),
    description: f.description.trim(),
    kind: f.kind,
    assignment_method: f.assignment_method,
    duration_minutes: Math.round(f.duration_minutes),
    color: f.color.toUpperCase(),
    is_active: f.is_active ? 1 : 0,
    is_secret: f.is_secret ? 1 : 0,
    requires_confirmation: f.requires_confirmation ? 1 : 0,
    schedule: team ? '' : f.schedule,
    buffer_before_min: f.buffer_before_min,
    buffer_after_min: f.buffer_after_min,
    min_notice_minutes: f.min_notice_minutes,
    window_days: f.window_days,
    max_per_day: f.max_per_day,
    max_per_week: f.max_per_week,
    per_email_active_cap: f.per_email_active_cap,
    seats: f.seats,
    show_seats_left: f.show_seats_left ? 1 : 0,
    location_type: f.location_type,
    location_value: needsValue(f.location_type) ? f.location_value.trim() : '',
    fallback_location: isProviderLocation(f.location_type) ? f.fallback_location : 'None',
    hosts: team ? f.hosts.map((h) => ({ host: h.host, role: h.role })) : [],
    questions: f.questions.map((q) => ({
      key: q.key,
      label: q.label.trim(),
      type: q.type,
      required: q.required ? 1 : 0,
      options: CHOICE_TYPES.includes(q.type) ? cleanOptions(q.options).join('\n') : '',
    })),
    reminders: f.reminders.map((m) => ({ minutes_before: m.minutes_before, recipient: m.recipient })),
  }
  if (sendsSlug(f)) out.slug = f.slug.trim()
  if (f.name) out.name = f.name
  if (team) out.team = f.team
  return out
}

export const needsValue = (t: LocationType) => t === 'Custom link' || t === 'Phone' || t === 'In person'
export const isProviderLocation = (t: LocationType) => t === 'Google Meet'
export const cleanOptions = (text: string) => text.split('\n').map((s) => s.trim()).filter(Boolean)

/** Which tab holds a field (for the error dot on a tab). */
export function tabOf(field: string): TabKey {
  if (['buffer_before_min', 'buffer_after_min', 'min_notice_minutes', 'window_days', 'max_per_day', 'max_per_week', 'per_email_active_cap', 'seats', 'show_seats_left', 'schedule'].includes(field)) return 'limits'
  if (['location_type', 'location_value', 'fallback_location'].includes(field)) return 'location'
  if (field === 'questions' || field.startsWith('questions.')) return 'questions'
  if (field === 'hosts' || field.startsWith('hosts.') || field === 'assignment_method') return 'team'
  return 'details'
}

export type FieldErrors = Record<string, string>

/** Checks the browser can do before asking the server. The server checks again. */
export function validate(f: EventTypeForm): FieldErrors {
  const e: FieldErrors = {}
  if (!f.title.trim()) e.title = __('Enter a title.')
  else if (f.title.length > 140) e.title = __('Use 140 characters or fewer.')
  // A derived link address is not sent (see sendsSlug), so it is not checked: the server makes a valid one.
  if (!sendsSlug(f)) {
    /* the server picks the link address */
  } else if (!f.slug.trim()) e.slug = __('Enter a link name.')
  else if (!SLUG_RE.test(f.slug)) e.slug = __('Use 3 to 50 letters, numbers and dashes. Start and end with a letter or number.')
  if (f.description.length > 4000) e.description = __('Use 4000 characters or fewer.')
  if (!Number.isInteger(f.duration_minutes) || f.duration_minutes < 5 || f.duration_minutes > 720) e.duration_minutes = __('Enter a whole number of minutes from 5 to 720.')
  if (!HEX_RE.test(f.color)) e.color = colourMessage()
  if (f.owner_kind === 'Team' && !f.team) e.team = __('Choose a team.')
  const int = (k: keyof EventTypeForm, min: number, max: number, msg: string) => {
    const v = f[k] as number
    if (!Number.isInteger(v) || v < min || v > max) e[k] = msg
  }
  int('buffer_before_min', 0, 120, __('Enter 0 to 120 minutes.'))
  int('buffer_after_min', 0, 120, __('Enter 0 to 120 minutes.'))
  int('min_notice_minutes', 0, 525600, __('Enter a time of 0 or more.'))
  int('window_days', 1, 730, __('Enter 1 to 730 days.'))
  int('max_per_day', 0, 1000, __('Enter 0 for no limit, or a number.'))
  int('max_per_week', 0, 5000, __('Enter 0 for no limit, or a number.'))
  int('per_email_active_cap', 1, 100, __('Enter 1 to 100.'))
  if (f.kind === 'Group') int('seats', 1, 500, __('Enter 1 to 500 seats.'))
  if (needsValue(f.location_type) && !f.location_value.trim()) {
    e.location_value =
      f.location_type === 'Custom link' ? __('Enter the meeting link.') : f.location_type === 'Phone' ? __('Enter a phone number or instructions.') : __('Enter the address.')
  } else if (f.location_type === 'Custom link' && !/^https?:\/\/\S+$/i.test(f.location_value.trim())) {
    e.location_value = __('Enter a link that starts with https://.')
  }
  const keys = new Set<string>()
  f.questions.forEach((q, i) => {
    if (!q.label.trim()) e[`questions.${i}.label`] = __('Enter the question.')
    if (keys.has(q.key)) e[`questions.${i}.label`] = __('Two questions have the same name. Change the wording.')
    keys.add(q.key)
    if (CHOICE_TYPES.includes(q.type) && cleanOptions(q.options).length < 1) e[`questions.${i}.options`] = __('Add at least one choice.')
  })
  if (f.owner_kind === 'Team' && TEAM_KINDS.includes(f.kind) && f.hosts.length === 0) e.hosts = __('Add at least one host.')
  if (!ASSIGNMENT_METHODS.includes(f.assignment_method)) e.assignment_method = __('Choose how the host is picked.')
  return e
}

/** The words a field goes by in the editor's error summary ("{label}: {message}", 44-ux-spec.md section 6.0). */
export function fieldLabel(field: string): string {
  const m = /^(questions|hosts)\.(\d+)\.(\w+)$/.exec(field)
  if (m) {
    const n = Number(m[2]) + 1
    if (m[1] === 'hosts') return __('Host {0}', [n])
    return m[3] === 'options' ? __('Question {0} choices', [n]) : __('Question {0}', [n])
  }
  const LABELS: Record<string, string> = {
    team: __('Who is this for?'),
    title: __('Title'),
    slug: __('Link name'),
    description: __('Description'),
    kind: __('Kind'),
    assignment_method: __('How the host is picked'),
    duration_minutes: __('Duration'),
    color: __('Colour'),
    schedule: __('Schedule'),
    buffer_before_min: __('Buffer before'),
    buffer_after_min: __('Buffer after'),
    min_notice_minutes: __('Minimum notice'),
    window_days: __('Booking window (days ahead)'),
    max_per_day: __('Daily limit'),
    max_per_week: __('Weekly limit'),
    per_email_active_cap: __('Open bookings per email'),
    seats: __('Seats'),
    location_type: __('Where do you meet?'),
    location_value: __('Location details'),
    fallback_location: __('If the video link cannot be created'),
    questions: __('Questions'),
    hosts: __('Hosts'),
  }
  return LABELS[field] || field
}

/** The data-testid of the control that holds a field, so the editor can move focus to it. */
export function fieldTestid(field: string): string {
  const m = /^(questions|hosts)\.(\d+)\.(\w+)$/.exec(field)
  if (m) {
    if (m[1] === 'hosts') return 'host-remove-' + m[2]
    return m[3] === 'options' ? `q-option-${m[2]}-0` : 'q-label-' + m[2]
  }
  const IDS: Record<string, string> = {
    team: 'f-owner',
    title: 'f-title',
    slug: 'f-slug',
    description: 'f-description',
    kind: 'f-kind',
    assignment_method: 'f-assignment-method',
    color: 'color-hex',
    schedule: 'f-schedule',
    buffer_before_min: 'f-buffer-before',
    buffer_after_min: 'f-buffer-after',
    min_notice_minutes: 'f-notice',
    window_days: 'f-window',
    max_per_day: 'f-max-day',
    max_per_week: 'f-max-week',
    per_email_active_cap: 'f-email-cap',
    seats: 'f-seats',
    location_type: 'f-location',
    location_value: 'f-location-value',
    fallback_location: 'f-fallback',
    questions: 'add-question',
    hosts: 'host-add',
  }
  // A preset duration is always valid, so a duration error sits on the custom minutes field.
  if (field === 'duration_minutes') return 'f-duration-custom'
  return IDS[field] || 'f-title'
}

/** Map a server INVALID error ({message, data.fields: [name]}) onto fields: every named field shows the message. */
export function serverFieldErrors(error: any): FieldErrors {
  const named = error?.data?.fields
  const msg = (Array.isArray(error?.messages) && error.messages[0]) || error?.message || __('Check this field.')
  // The controller names each wrong field with its own message ({field: message}).
  if (named && typeof named === 'object' && !Array.isArray(named)) {
    return Object.fromEntries(Object.entries(named as Record<string, unknown>).map(([k, m]) => [k, String(m || msg)]))
  }
  let fields: string[] = Array.isArray(named) ? named : []
  // A plain validation error ("You already have an event type with this slug.") names no field.
  if (!fields.length && /\bslug\b/i.test(String(msg))) fields = ['slug']
  const out: FieldErrors = {}
  for (const f of fields) out[f] = String(msg)
  return out
}

/** The fields an existing event type may change: who owns it is set once, at Create (permission level 1). */
export const OWNER_FIELDS = ['name', 'owner_kind', 'host', 'team'] as const
export function withoutOwner(payload: Record<string, any>): Record<string, any> {
  const out = { ...payload }
  for (const key of OWNER_FIELDS) delete out[key]
  return out
}

export function kindLabel(k: string): string {
  return { 'One-on-one': __('One-on-one'), 'Round robin': __('Round robin'), Collective: __('Collective'), Group: __('Group') }[k] || k
}

/** "/book/h/ana/intro" -> "/book/e/h/ana/intro" (the embed route without page chrome). */
export function embedPath(url: string): string {
  return url.replace(/^(\/book)\//, '$1/e/')
}
export function previewPath(url: string): string {
  return url + (url.includes('?') ? '&' : '?') + 'preview=1'
}

/** Teams the user may make event types for (host.list_teams `can_manage`: a team manager or an admin). A plain member
 * is refused by the server at Create, so those teams are not offered. */
export const ownableTeams = <T extends { can_manage?: boolean }>(teams: T[]): T[] => teams.filter((t) => t.can_manage !== false)

/**
 * The hosts a new team event type starts with: every active member of the owner team, in the team's order, rotating
 * (all included for Collective), so a manager does not add again the people the admin put in the team. Returns null
 * when the current hosts already belong to this team (the manager's own choice is kept) or the team has no members.
 */
export function teamHostsFor(
  current: EventHostRow[],
  members: { name: string; display_name: string; photo?: string }[],
  kind: Kind,
): EventHostRow[] | null {
  if (!members.length) return null
  const names = new Set(members.map((m) => m.name))
  if (current.length && current.every((h) => names.has(h.host))) return null
  const role: EventHostRow['role'] = kind === 'Collective' ? 'Fixed' : 'Rotating'
  return members.map((m) => ({ host: m.name, display_name: m.display_name, role, ...(m.photo ? { photo: m.photo } : {}) }))
}
