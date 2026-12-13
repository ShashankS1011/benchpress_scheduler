// @vitest-environment jsdom
// A-05 (44-ux.md §1 and §4), Option C (design.md §5.1, hallmark-fresh-review.md): the Assignment rules section. The
// list states (loading, empty with and without round robin event types, error, forbidden, offline, orphan note,
// offline note), the list grouped by team (Several teams, Not in use), the row summaries, the switch (refusal puts it
// back with the reason in the row), delete, and the rule page by the address (`rule=new`, `rule=<name>`, not found,
// focus back on the rule's name).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

const get = vi.fn()
const post = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) }, ApiError: class extends Error {} }))
// frappe.client goes through frappe-ui's createResource; its calls land in the same `post` mock, by method
vi.mock('frappe-ui', () => ({ createResource: (o: { url: string }) => ({ submit: (p: unknown) => post(o.url, p) }) }))
import AssignmentRules from './AssignmentRules.vue'
import { connection } from '@/stores/ui'

const OPTS = {
  time_zone: 'UTC',
  event_types: [
    { name: 'ET1', title: 'Support call', team: 'S', team_title: 'Sales', is_active: 1, questions: [], hosts: [{ host: 'H2', display_name: 'Ravi' }] },
    { name: 'ET0', title: 'Product demo', team: 'S', team_title: 'Sales', is_active: 1, questions: [], hosts: [] },
    { name: 'ET2', title: 'Onboarding call', team: 'U', team_title: 'Support', is_active: 1, questions: [], hosts: [] },
  ],
}
const rule = (over: Record<string, unknown> = {}) => ({
  name: 'R1', title: 'Hardware questions', enabled: 1, priority: 10, rule: 'Round Robin',
  event_types: [{ name: 'ET1', title: 'Support call', kind: 'Round robin', is_active: 1 }],
  question_key: 'product', question_label: 'Which product is this about?', question_type: 'dropdown', answer_values: ['Hardware'], days: [],
  hosts: [{ host: 'H2', display_name: 'Ravi' }, { host: 'H3', display_name: 'Meena' }],
  last_host: 'H2', last_host_name: 'Ravi', ...over,
})
const fail = (status: number, extra: Record<string, unknown> = {}) => Object.assign(new Error('x'), { status, code: null, messages: [], data: {}, ...extra })

const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null
const tid = (id: string) => q(`[data-testid="${id}"]`)
let w: VueWrapper | undefined
let router: Router

async function makeRouter(query: Record<string, string> = {}) {
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }, { path: '/teams', component: { template: '<div />' } }] })
  await router.push({ path: '/', query: { settings: 'assignment-rules', ...query } })
  await router.isReady()
  return router
}
async function page(rules: unknown, opts: unknown = OPTS, query: Record<string, string> = {}) {
  get.mockImplementation((url: string) => {
    if (url === 'admin.list_assignment_rules') return rules instanceof Error ? Promise.reject(rules) : Promise.resolve(rules)
    if (url === 'admin.get_assignment_rule_options') return opts instanceof Error ? Promise.reject(opts) : Promise.resolve(opts)
    return Promise.resolve(null)
  })
  await makeRouter(query)
  w = mount(AssignmentRules, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return w
}

describe('Assignment rules', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    connection.offline = false
  })
  afterEach(() => {
    w?.unmount()
    w = undefined
    document.body.replaceChildren()
    connection.offline = false
  })

  it('shows nothing for a second while loading, then the outline', async () => {
    vi.useFakeTimers()
    get.mockImplementation(() => new Promise(() => {}))
    vi.useRealTimers()
    await makeRouter()
    vi.useFakeTimers()
    w = mount(AssignmentRules, { attachTo: document.body, global: { plugins: [router] } })
    await flushPromises()
    expect(tid('rules-loading')?.textContent).toContain('Loading Assignment rules')
    expect(tid('rules-loading')?.querySelector('[aria-hidden="true"]')).toBeNull()
    vi.advanceTimersByTime(1100)
    await flushPromises()
    expect(tid('rules-loading')?.querySelector('[aria-hidden="true"]')).not.toBeNull()
    vi.useRealTimers()
  })

  it('groups the rules by team, each row saying what it covers and who gets the meeting', async () => {
    await page([
      rule(),
      rule({ name: 'R2', title: 'Weekend', enabled: 0, priority: 0, rule: 'Load Balancing', question_key: '', question_label: '', question_type: '', answer_values: [], days: ['Saturday', 'Sunday'], last_host: '', last_host_name: '', event_types: [{ name: 'ET1', title: 'Support call' }, { name: 'ET0', title: 'Product demo' }] }),
      rule({ name: 'R3', title: 'Across', event_types: [{ name: 'ET1', title: 'Support call' }, { name: 'ET2', title: 'Onboarding call' }] }),
      rule({ name: 'R4', title: 'Old', event_types: [{ name: 'GONE', title: 'Intro call' }] }),
    ])
    expect(q('h1')?.textContent).toBe('Assignment rules')
    expect(tid('rules-note')?.textContent).toBe("Rules send round robin bookings to the hosts you choose, by event type, the invitee's answer or the day.")
    expect(tid('rule-new')?.textContent).toContain('New rule')
    expect(tid('rule-new')?.getAttribute('href')).toBe('/?settings=assignment-rules&rule=new')
    // Team groups (a team without a rule has none), then Several teams, then Not in use; one table each.
    const groups = [...document.body.querySelectorAll('[data-testid="rules-list"] > section')]
    expect(groups.map((g) => g.querySelector('h2')?.textContent)).toEqual(['Sales', 'Several teams', 'Not in use'])
    expect(groups[0].querySelector('[data-testid="rules-group-types"]')?.textContent?.trim()).toBe('Round robin event types: Support call, Product demo')
    expect(groups[2].textContent).toContain('Their event types are no longer round robin')
    expect([...groups[0].querySelectorAll('[data-testid^="rule-row-"]')].map((r) => r.getAttribute('data-testid'))).toEqual(['rule-row-R1', 'rule-row-R2'])
    // One column template; only the first group shows its header, every table is named by its group.
    expect(groups[0].querySelector('.ui-table, div')?.className).toContain('[&_table]:table-fixed')
    expect(groups[1].querySelector('caption')?.textContent).toBe('Several teams')
    expect(groups[0].querySelector('.ui-head-hidden')).toBeNull()
    expect(groups[1].querySelector('.ui-head-hidden')).not.toBeNull()
    expect(groups[1].querySelectorAll('th').length).toBe(5)
    expect([...groups[0].querySelectorAll('th')].map((t) => t.textContent?.trim())).toEqual(['Rule', 'Who gets the meeting', 'Priority', 'On', 'Delete'])
    const r1 = tid('rule-row-R1')!
    expect(r1.querySelector('[data-testid=rule-title]')?.getAttribute('aria-label')).toBe('Edit Hardware questions')
    expect(r1.querySelector('[data-testid=rule-title]')?.getAttribute('href')).toBe('/?settings=assignment-rules&rule=R1')
    expect(r1.querySelector('[data-testid=rule-scope]')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
      'Support call, when "Which product is this about?" is Hardware, every day',
    )
    expect(r1.querySelector('[data-testid=rule-event-types]')?.textContent).toBe('Support call')
    expect(r1.querySelector('[data-testid=rule-condition]')?.textContent).toBe('when "Which product is this about?" is Hardware')
    expect(r1.querySelector('[data-testid=rule-days]')?.textContent).toBe('every day')
    expect(r1.querySelector('[data-testid=rule-hosts]')?.textContent).toBe('Ravi, then Meena')
    expect(r1.querySelector('[data-testid=rule-method]')?.textContent).toBe('Round robin')
    expect(r1.querySelector('[data-testid=rule-last-host]')?.textContent).toBe('Last assigned: Ravi')
    expect(r1.querySelector('[data-testid=rule-priority]')?.textContent).toBe('10')
    expect(r1.querySelector('[data-testid=rule-off]')).toBeNull()
    expect(r1.querySelector('[data-testid=rule-enabled]')?.getAttribute('aria-label')).toBe('Use Hardware questions')
    expect(r1.querySelector('[data-testid=rule-delete]')?.getAttribute('aria-label')).toBe('Delete Hardware questions')
    const r2 = tid('rule-row-R2')!
    expect(r2.querySelector('[data-testid=rule-off]')?.textContent).toContain('Off')
    expect(r2.querySelector('[data-testid=rule-scope]')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('Support call and Product demo, on Sat, Sun')
    expect(r2.querySelector('[data-testid=rule-condition]')).toBeNull()
    expect(r2.querySelector('[data-testid=rule-hosts]')?.textContent).toBe('Ravi or Meena')
    expect(r2.querySelector('[data-testid=rule-method]')?.textContent).toBe('Load balancing')
    expect(r2.querySelector('[data-testid=rule-last-host]')).toBeNull()
    expect(tid('rules-how')?.textContent?.trim()).toBe('When no rule fits, or none that fits has a host free, the event type picks from its own hosts.')
  })

  it('the address opens the rule page in place of the list; Back brings focus to the rule\'s name', async () => {
    await page([rule()], OPTS, { rule: 'R1' })
    expect(tid('rules-list')).toBeNull()
    expect(tid('rule-editor')).not.toBeNull()
    expect(tid('rule-editor-title')?.textContent?.trim()).toBe('Hardware questions')
    tid('rule-back')!.click()
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ settings: 'assignment-rules' })
    expect(tid('rule-editor')).toBeNull()
    expect(document.activeElement).toBe(tid('rule-row-R1')!.querySelector('[data-testid=rule-title]'))
    // New rule opens the page; a name that is not there says so.
    await router.push({ path: '/', query: { settings: 'assignment-rules', rule: 'new' } })
    await flushPromises()
    expect(tid('rule-editor-title')?.textContent?.trim()).toBe('New rule')
    await router.push({ path: '/', query: { settings: 'assignment-rules', rule: 'NOPE' } })
    await flushPromises()
    expect(tid('rule-not-found')?.textContent).toContain('This rule is not here')
  })

  it('empty: explains what a rule does, with New rule', async () => {
    await page([])
    expect(tid('rules-empty')?.textContent).toContain('No assignment rules yet')
    expect(tid('rules-empty-new')).not.toBeNull()
    expect(tid('rule-new')).not.toBeNull()
  })

  it('empty with no round robin event type: points to Teams and hides New rule', async () => {
    await page([], { ...OPTS, event_types: [] })
    expect(tid('rules-no-rr')?.textContent).toContain('No round robin event types yet')
    expect(tid('rules-no-rr-teams')?.textContent).toContain('Open Teams')
    expect(tid('rule-new')).toBeNull()
  })

  it('rules but no round robin event type left: the orphan note, no New rule', async () => {
    await page([rule()], { ...OPTS, event_types: [] })
    expect(tid('rules-orphan-note')?.textContent).toContain('None of these rules can be used now')
    expect(tid('rule-new')).toBeNull()
  })

  it('error, forbidden and offline states', async () => {
    await page(fail(500))
    expect(tid('rules-error')?.textContent).toContain('Assignment rules did not load')
    w!.unmount()
    document.body.replaceChildren()
    await page(fail(403))
    expect(tid('rules-forbidden')?.textContent).toContain('Only Scheduler admins can see assignment rules. Ask a Scheduler admin in your workspace for access.')
    w!.unmount()
    document.body.replaceChildren()
    await page(fail(0))
    expect(tid('rules-offline')?.textContent).toContain('You are offline')
  })

  it('offline with the list shown: the note, and every change disabled', async () => {
    await page([rule()])
    connection.offline = true
    await flushPromises()
    expect(tid('rules-offline-note')?.textContent).toContain('Rules can be changed again when you are back online.')
    expect(tid('rule-new')?.hasAttribute('href')).toBe(false)
    expect(tid('rule-new')?.getAttribute('aria-disabled')).toBe('true')
    expect(tid('rule-delete')?.hasAttribute('disabled')).toBe(true)
    expect(tid('rule-enabled')?.hasAttribute('disabled') || tid('rule-enabled')?.hasAttribute('data-disabled')).toBe(true)
  })

  it('switch: acts at once; a refusal puts it back and says why in the row', async () => {
    await page([rule({ enabled: 0 })])
    post.mockRejectedValue(fail(417, { code: 'INVALID', data: { fields: { event_types: 'Support call is not a round robin event type any more. Remove it.' } } }))
    tid('rule-enabled')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.client.set_value', { doctype: 'Scheduler Assignment Rule', name: 'R1', fieldname: 'disabled', value: 0 })
    expect(tid('rule-enabled')?.getAttribute('data-state')).toBe('unchecked')
    expect(tid('rule-row-error')?.textContent).toBe('Not changed. Support call is not a round robin event type any more. Remove it.')
    post.mockReset().mockResolvedValue(rule({ enabled: 1 }))
    tid('rule-enabled')!.click()
    await flushPromises()
    expect(tid('rule-enabled')?.getAttribute('data-state')).toBe('checked')
    expect(tid('rule-row-error')).toBeNull()
    expect(tid('rule-off')).toBeNull()
  })

  it('delete asks first, keeps the rule on Keep, removes it on Delete rule', async () => {
    await page([rule(), rule({ name: 'R2', title: 'Weekend' })])
    tid('rule-row-R1')!.querySelector<HTMLElement>('[data-testid=rule-delete]')!.click()
    await flushPromises()
    expect(tid('rule-delete-dialog')?.textContent).toContain('Delete Hardware questions?')
    expect(tid('rule-delete-dialog')?.textContent).toContain('Bookings it already assigned keep their host.')
    expect(tid('rule-delete-keep')?.textContent).toContain('Keep rule')
    post.mockRejectedValueOnce(fail(404, { messages: ['Not found.'] }))
    tid('rule-delete-confirm')!.click()
    await flushPromises()
    expect(tid('rule-delete-error')?.textContent).toBe('Not deleted. Not found.')
    post.mockResolvedValue({ ok: true })
    tid('rule-delete-confirm')!.click()
    await flushPromises()
    expect(post).toHaveBeenLastCalledWith('frappe.client.delete', { doctype: 'Scheduler Assignment Rule', name: 'R1' })
    expect(tid('rule-row-R1')).toBeNull()
    expect(tid('rule-row-R2')).not.toBeNull()
  })
})
