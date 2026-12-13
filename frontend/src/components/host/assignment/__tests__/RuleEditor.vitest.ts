// @vitest-environment jsdom
// Option C (design.md §5.2, hallmark-fresh-review.md): the rule page inside Settings. The live sentence, team first
// (one team as text, changing Team with ticked event types asks first, the Team value on Edit from the stored types),
// a stale event type (a ticked box, a calm line, nothing red until Save; no duplicate row), the question select keeps
// a picked question, the one-click host add and the search box, the host order, checks on Save and the server's
// field errors, and leaving with changes (Cancel, another section through the router, reload).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

const get = vi.fn()
const post = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) }, ApiError: class extends Error {} }))
// frappe.client goes through frappe-ui's createResource; its calls land in the same `post` mock, by method
vi.mock('frappe-ui', () => ({ createResource: (o: { url: string }) => ({ submit: (p: unknown) => post(o.url, p) }) }))
import RuleEditor from '../RuleEditor.vue'
import type { RuleOptions, RuleRow } from '../model'

const product = { key: 'product', label: 'Which product?', type: 'dropdown', options: ['Hardware', 'Software', 'Billing'] }
const notes = { key: 'notes', label: 'Notes', type: 'short text', options: [] }
const RAVI = { host: 'H1', display_name: 'Ravi' }
const MEENA = { host: 'H2', display_name: 'Meena' }
const ASHA = { host: 'H3', display_name: 'Asha' }
const ONE_TEAM: RuleOptions = {
  time_zone: 'Asia/Kolkata',
  event_types: [
    { name: 'PD', title: 'Product demo', team: 'S', team_title: 'Sales', is_active: 1, questions: [product, notes], hosts: [ASHA, RAVI, MEENA] },
    { name: 'SC', title: 'Support call', team: 'S', team_title: 'Sales', is_active: 0, questions: [notes], hosts: [RAVI] },
  ],
}
const TWO_TEAMS: RuleOptions = {
  ...ONE_TEAM,
  event_types: [...ONE_TEAM.event_types, { name: 'ON', title: 'Onboarding call', team: 'U', team_title: 'Support', is_active: 1, questions: [], hosts: [ASHA] }],
}
const RULE: RuleRow = {
  name: 'R1', title: 'Hardware questions', enabled: 1, priority: 10, rule: 'Round Robin',
  event_types: [{ name: 'PD', title: 'Product demo', kind: 'Round robin', is_active: 1 }],
  question_key: 'product', question_label: 'Which product?', question_type: 'dropdown', answer_values: ['Hardware'], days: [],
  hosts: [RAVI, MEENA], last_host: 'H1', last_host_name: 'Ravi',
}

const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null
const tid = (id: string) => q(`[data-testid="${id}"]`)
const text = (id: string) => (tid(id)?.textContent || '').replace(/\s+/g, ' ').trim()
let w: VueWrapper | undefined
let router: Router

async function open(rule: RuleRow | null = null, options: RuleOptions = ONE_TEAM) {
  get.mockResolvedValue(options)
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  await router.push({ path: '/', query: { settings: 'assignment-rules', rule: rule ? rule.name : 'new' } })
  await router.isReady()
  w = mount(RuleEditor, { attachTo: document.body, props: { rule, options }, global: { plugins: [router] } })
  await flushPromises()
  return w
}
async function submit() {
  tid('rf-form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  await flushPromises()
}
function type(testid: string, value: string) {
  const el = tid(testid) as HTMLInputElement
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
}
const select = (testid: string) => w!.findAllComponents({ name: 'UiSelect' }).find((c) => c.vm.$attrs['data-testid'] === testid)!
const selectValues = (testid: string) => (select(testid).props('options') as { value: string }[]).map((o) => o.value)

describe('RuleEditor (Option C)', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
  })
  afterEach(() => {
    w?.unmount()
    w = undefined
    document.body.replaceChildren()
  })

  it('New: the words, one team shown as text, focus in Rule name, the save button described by the sentence', async () => {
    await open()
    expect(text('rule-editor-title')).toBe('New rule')
    expect(tid('rule-back')?.getAttribute('aria-label')).toBe('Back to Assignment rules')
    expect(text('rule-sentence')).toBe('Choose which bookings this rule is for.')
    expect(text('rf-team')).toBe('Team Sales')
    expect(text('rf-save')).toBe('Create rule')
    expect(tid('rf-save')?.getAttribute('aria-describedby')).toBe('rule-sentence')
    expect(tid('rule-sentence')?.getAttribute('aria-live')).toBeNull()
    expect(document.activeElement?.getAttribute('data-testid')).toBe('rf-title')
    // The pinned bar: Cancel, then Create rule, in that DOM order.
    const order = [...tid('rf-actions')!.querySelectorAll('[data-testid^="rf-"]')].map((e) => e.getAttribute('data-testid'))
    expect(order.indexOf('rf-cancel')).toBeLessThan(order.indexOf('rf-save'))
    // The event types are the team's; an inactive one says ", off". No Priority before the columns.
    expect(text('rf-event-types')).toContain('Product demo')
    expect(q('label[for="rf-et-cb-SC"]')?.textContent?.trim()).toBe('Support call, off')
    expect(q('[data-testid="rf-days"] [data-testid="rf-day-mon"] .sr-only')?.textContent).toBe('Monday')
    expect(text('rule-editor')).toContain('Day of the meeting (Asia/Kolkata). None picked means every day.')
    const all = [...document.querySelectorAll('[data-testid]')].map((e) => e.getAttribute('data-testid'))
    expect(all.indexOf('rf-priority')).toBeGreaterThan(all.indexOf('rf-host-add'))
    expect(all.indexOf('rf-priority')).toBeGreaterThan(all.indexOf('rf-method'))
  })

  it('the sentence follows every change, ending "Other event types are not affected."', async () => {
    await open()
    tid('rf-et-PD')!.click()
    await flushPromises()
    expect(text('rule-sentence')).toBe('Product demo bookings go to the hosts you choose. Other event types are not affected.')
    select('rf-question').vm.$emit('update:modelValue', 'product')
    await flushPromises()
    tid('rf-answer-0')!.click()
    tid('rf-host-add-H1')!.click()
    await flushPromises()
    tid('rf-host-add-H2')!.click()
    await flushPromises()
    expect(text('rule-sentence')).toBe(
      'When "Which product?" is Hardware, Product demo bookings go to Ravi, then Meena, taking turns. Other event types are not affected.',
    )
    tid('rf-method-load-balancing')!.click()
    await flushPromises()
    expect(text('rule-sentence')).toContain('go to Ravi or Meena, whoever has fewer upcoming meetings.')
    expect(text('rf-method-help')).toBe('The free host with the fewest upcoming meetings gets it. Ties go to the higher host.')
    // Select all ticks the team's event types today, and the sentence says "has today".
    tid('rf-et-all')!.click()
    await flushPromises()
    expect(text('rf-et-all')).toBe('Clear all')
    expect(text('rule-sentence')).toMatch(/^When "Which product\?" is Hardware, bookings of every round robin event type Sales has today go to /)
    // The answers group has its legend and the empty-answer line.
    expect(q('[data-testid="rf-answers"] legend')?.textContent?.trim()).toBe('Answer is')
    expect(text('rf-empty-answer-note')).toBe('A booking with no answer to this question does not fit.')
  })

  it('several teams: changing Team with ticked event types asks first; Keep changes nothing', async () => {
    await open(null, TWO_TEAMS)
    expect(selectValues('rf-team')).toEqual(['S', 'U', '*several*'])
    // Nothing ticked: the team just changes.
    select('rf-team').vm.$emit('update:modelValue', 'U')
    await flushPromises()
    expect(tid('rf-team-dialog')).toBeNull()
    expect(tid('rf-et-ON')).not.toBeNull()
    expect(tid('rf-et-PD')).toBeNull()
    select('rf-team').vm.$emit('update:modelValue', 'S')
    await flushPromises()
    tid('rf-et-PD')!.click()
    await flushPromises()
    select('rf-team').vm.$emit('update:modelValue', 'U')
    await flushPromises()
    expect(text('rf-team-dialog')).toContain('Change team?')
    expect(text('rf-team-dialog')).toContain('Product demo is unticked.')
    expect(text('rf-team-keep')).toBe('Keep Sales')
    tid('rf-team-keep')!.click()
    await flushPromises()
    expect(tid('rf-et-PD')?.getAttribute('data-state')).toBe('checked')
    // "Several teams" drops nothing, so it does not ask; the types show under each team's name.
    select('rf-team').vm.$emit('update:modelValue', '*several*')
    await flushPromises()
    expect(tid('rf-team-dialog')).toBeNull()
    expect(text('rf-event-types')).toMatch(/Sales.*Product demo.*Support.*Onboarding call/)
    expect(tid('rf-et-PD')?.getAttribute('data-state')).toBe('checked')
    // Confirming a change unticks.
    select('rf-team').vm.$emit('update:modelValue', 'U')
    await flushPromises()
    tid('rf-team-confirm')!.click()
    await flushPromises()
    expect(tid('rf-et-PD')).toBeNull()
    expect(text('rule-sentence')).toBe('Choose which bookings this rule is for.')
  })

  it('Edit: Team from the stored event types, focus on the h1, the last host, one row per event type', async () => {
    await open({ ...RULE, event_types: [...RULE.event_types, { name: 'ON', title: 'Onboarding call', kind: 'Round robin', is_active: 1 }] }, TWO_TEAMS)
    expect(select('rf-team').props('modelValue')).toBe('*several*')
    expect(document.activeElement?.getAttribute('data-testid')).toBe('rule-editor-title')
    expect(text('rf-save')).toBe('Save rule')
    expect(text('rf-last-host')).toBe('Last assigned: Ravi. The next booking starts after them.')
    // The designer's bug 1: every event type once, no error on open.
    expect(document.querySelectorAll('[data-testid="rf-et-PD"]').length).toBe(1)
    expect(document.querySelectorAll('[data-testid="rf-et-ON"]').length).toBe(1)
    expect(tid('rf-event-types-error')).toBeNull()
    w!.unmount()
    document.body.replaceChildren()
    await open(RULE)
    expect(text('rf-team')).toBe('Team Sales')
    expect(document.querySelectorAll('[data-testid="rf-et-PD"]').length).toBe(1)
  })

  it('a stale event type: a ticked box, one calm line, nothing red until Save; the picked question keeps its value', async () => {
    const stale = { ...RULE, event_types: [{ name: 'OLD', title: 'Support call', kind: 'One-on-one', is_active: 1 }] }
    await open(stale)
    expect(q('label[for="rf-et-cb-OLD"]')?.textContent?.trim()).toBe('Support call, no longer round robin')
    expect(tid('rf-et-OLD')?.getAttribute('data-state')).toBe('checked')
    expect(text('rf-stale-note')).toBe('Support call is no longer round robin. Untick it, then save.')
    expect(document.querySelectorAll('[data-testid="rule-editor"] [data-invalid], [data-testid$="-error"]').length).toBe(0)
    // The designer's bug 2: a picked question is not told to choose an event type, and its answers show as they are.
    expect(select('rf-question').props('help')).toBeUndefined()
    expect(select('rf-question').props('disabled')).toBe(false)
    expect(select('rf-question').props('modelValue')).toBe('product')
    expect(text('rf-answers')).toContain('Hardware')
    expect(text('rf-answers')).not.toContain('no longer a choice')
    expect(tid('rf-answer-0')?.getAttribute('data-state')).toBe('checked')
    await submit()
    expect(post).not.toHaveBeenCalled()
    expect(text('rf-event-types-error')).toContain('Support call is not a round robin event type any more. Remove it.')
    // Unticking it removes the box and the line.
    tid('rf-et-OLD')!.click()
    await flushPromises()
    expect(tid('rf-et-OLD')).toBeNull()
    expect(tid('rf-stale-note')).toBeNull()
  })

  it('unticking an event type keeps a host who no longer fits, with the reason under the row', async () => {
    await open({ ...RULE, question_key: '', question_label: '', question_type: '', answer_values: [] })
    expect(tid('rf-host-error-1')).toBeNull()
    tid('rf-et-SC')!.click()
    tid('rf-et-PD')!.click()
    await flushPromises()
    expect(text('rf-host-1')).toContain('Meena')
    expect(text('rf-host-error-1')).toContain('Meena is not a rotating host on the chosen event types.')
  })

  // R2-02 / DR2-03: the host rows keep the photo the API sends (saved rule and a one-click add), as the Team tab does.
  it("shows each host's photo in the ordered list, from the saved rule and from a one-click add", async () => {
    const PHOTO_OPTS: RuleOptions = {
      ...ONE_TEAM,
      event_types: ONE_TEAM.event_types.map((e) => ({ ...e, hosts: e.hosts.map((h) => (h.host === 'H3' ? { ...h, photo: '/files/asha.png' } : h)) })),
    }
    await open({ ...RULE, hosts: [{ ...RAVI, photo: '/files/ravi.png' }, MEENA] }, PHOTO_OPTS)
    const srcs = () =>
      w!
        .findAllComponents({ name: 'UiAvatar' })
        .filter((a) => tid('rf-hosts')!.contains(a.element as Node))
        .map((a) => a.props('src'))
    expect(srcs()).toEqual(['/files/ravi.png', null])
    tid('rf-host-add-H3')!.click()
    await flushPromises()
    expect(srcs()).toEqual(['/files/ravi.png', null, '/files/asha.png'])
  })

  it('adds hosts in one click for up to six, else the search box; the order is the turn order', async () => {
    post.mockResolvedValue({ ...RULE, hosts: [MEENA, RAVI] })
    await open(RULE)
    expect(tid('rf-host-add')?.getAttribute('role')).toBe('group')
    expect(tid('rf-host-add-H3')?.getAttribute('aria-label')).toBe('Add Asha')
    expect(tid('rf-host-add-H1')).toBeNull()
    expect(tid('rf-host-up-0')?.getAttribute('aria-disabled')).toBe('true')
    tid('rf-host-down-0')!.click()
    await flushPromises()
    expect(text('rf-host-0')).toContain('Meena')
    expect(text('rf-hosts-status')).toContain('Ravi is now number 2 of 2.')
    expect(text('rule-sentence')).toContain('go to Meena, then Ravi, taking turns.')
    tid('rf-host-add-H3')!.click()
    await flushPromises()
    expect(text('rf-host-2')).toContain('Asha')
    expect(text('rf-host-add-done')).toBe('Every rotating host of these event types is in the list.')
    tid('rf-host-remove-2')!.click()
    await flushPromises()
    await submit()
    expect(post.mock.calls[0][0]).toBe('frappe.client.set_value')
    expect(post.mock.calls[0][1]).toMatchObject({ doctype: 'Scheduler Assignment Rule', name: 'R1' })
    expect(post.mock.calls[0][1].fieldname).toMatchObject({ hosts: [{ host: 'H2' }, { host: 'H1' }], question_key: 'product', answer_values: 'Hardware', priority: 10 })
    expect(w!.emitted('saved')?.[0]?.[0]).toMatchObject({ name: 'R1' })
    w!.unmount()
    document.body.replaceChildren()
    // Seven rotating hosts: the search box.
    const many = Array.from({ length: 7 }, (_, i) => ({ host: 'M' + i, display_name: 'Host ' + i }))
    await open(null, { ...ONE_TEAM, event_types: [{ ...ONE_TEAM.event_types[0], hosts: many }] })
    tid('rf-et-PD')!.click()
    await flushPromises()
    expect(w!.findComponent({ name: 'UiCombobox' }).exists()).toBe(true)
    expect((w!.findComponent({ name: 'UiCombobox' }).props('options') as unknown[]).length).toBe(7)
  })

  it('checks on Save, with the summary for more than three fields', async () => {
    await open()
    type('rf-title', 'Hardware')
    await flushPromises()
    await submit()
    expect(post).not.toHaveBeenCalled()
    expect(text('rf-event-types-error')).toContain('Choose at least one event type.')
    expect(tid('rf-error-summary')).toBeNull()
    expect(document.activeElement?.getAttribute('data-testid')).toBe('rf-et-PD')
    type('rf-title', '')
    w!.findComponent({ name: 'UiNumberField' }).vm.$emit('update:modelValue', null)
    await flushPromises()
    await submit()
    expect(text('rf-error-summary')).toContain('Not saved: 4 fields need a change')
    expect(document.activeElement).toBe(tid('rf-error-summary'))
  })

  it('server field errors land by their field; a refusal with no field says "Not saved" in the bar', async () => {
    post.mockRejectedValueOnce(
      Object.assign(new Error('x'), { status: 417, code: 'INVALID', messages: ['x'], data: { fields: { title: 'Another rule has this name. Choose another.', 'hosts.1': 'Meena is already in the list.' } } }),
    )
    await open(RULE)
    await submit()
    expect(text('rf-title-error')).toContain('Another rule has this name. Choose another.')
    expect(text('rf-host-error-1')).toContain('Meena is already in the list.')
    expect(document.activeElement?.getAttribute('data-testid')).toBe('rf-title')
    post.mockRejectedValueOnce(Object.assign(new Error('Rule busy.'), { status: 500, code: null, messages: ['Rule busy.'], data: {} }))
    type('rf-title', 'Hardware questions 2')
    await flushPromises()
    await submit()
    expect(text('rf-not-saved')).toBe('Not saved. Rule busy.')
  })

  it('leaving: Back without changes goes at once; with changes Cancel, another section and a reload ask first', async () => {
    await open(RULE)
    tid('rule-back')!.click()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ settings: 'assignment-rules' })
    w!.unmount()
    document.body.replaceChildren()

    await open(RULE)
    type('rf-title', 'Changed')
    await flushPromises()
    tid('rf-cancel')!.click()
    await flushPromises()
    expect(text('rf-discard-dialog')).toContain('Discard your changes?')
    tid('rf-discard-keep')!.click()
    await flushPromises()
    expect(router.currentRoute.value.query.rule).toBe('R1')
    // Another Settings section (and the browser's Back, Escape and Close, which change the address too).
    await router.replace({ path: '/', query: { settings: 'people' } })
    await flushPromises()
    expect(router.currentRoute.value.query.settings).toBe('assignment-rules')
    expect(text('rf-discard-dialog')).toContain('Discard your changes?')
    // A reload.
    const ev = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(ev)
    expect(ev.defaultPrevented).toBe(true)
    tid('rf-discard-confirm')!.click()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ settings: 'people' })
  })

  it('shows the options error with Try again when they do not load', async () => {
    get.mockRejectedValue(Object.assign(new Error('x'), { status: 500, code: null, messages: [], data: {} }))
    router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
    await router.push('/?settings=assignment-rules&rule=new')
    w = mount(RuleEditor, { attachTo: document.body, props: { rule: null, options: null }, global: { plugins: [router] } })
    await flushPromises()
    expect(text('rf-options-error')).toContain('The rule form did not load')
    expect(tid('rf-save')?.hasAttribute('disabled')).toBe(true)
    get.mockResolvedValue(ONE_TEAM)
    tid('rf-retry')!.click()
    await flushPromises()
    expect(tid('rf-title')).not.toBeNull()
    expect(document.activeElement?.getAttribute('data-testid')).toBe('rf-title')
  })
})
