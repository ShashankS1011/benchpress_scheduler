// @vitest-environment jsdom
// SEC-03: a team manager edits the team's name and description; only an admin changes the members.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
const post = vi.fn()
const admin = { value: false }
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: vi.fn() } }))
// frappe.client: reads go to `get`, writes to `post`, each with the method's dotted name
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => ({
    fetch: (params: unknown) => get(options.url, params),
    submit: (params: unknown) => post(options.url, params),
  }),
}))
vi.mock('@/lib/myHost', () => ({ getMyHost: () => Promise.resolve('H1') }))
vi.mock('@/stores/session', () => ({ isAdmin: () => admin.value }))
vi.mock('vue-router', async (orig) => ({ ...((await orig()) as object), useRoute: () => ({ params: { name: 'TEAM-1' }, query: {} }) }))
import TeamDetail from './TeamDetail.vue'

const team = {
  name: 'TEAM-1',
  title: 'Demo Sales',
  slug: 'demo-sales',
  description: '',
  members: [
    { host: 'H1', is_manager: 1 },
    { host: 'H2', is_manager: 0 },
  ],
}
const NAMES = [
  { name: 'H1', display_name: 'Demo Host One' },
  { name: 'H2', display_name: 'Demo Host Two' },
]
// the add-member picker finds active hosts as the admin types, never the members already listed
const isPicker = (params: any) => Array.isArray(params?.filters) && params.filters.some((f: unknown[]) => f[0] === 'is_active')

function routeGet(url: string, params: any) {
  if (url === 'frappe.client.get') return Promise.resolve(team)
  if (url === 'frappe.client.get_list' && isPicker(params)) return Promise.resolve([{ name: 'H9', display_name: 'Demo Admin' }])
  if (url === 'frappe.client.get_list') return Promise.resolve(NAMES)
  return Promise.resolve({ rule_text: '', rows: [] })
}
const pickerCalls = () => get.mock.calls.filter(([url, params]) => url === 'frappe.client.get_list' && isPicker(params))

async function openEditor() {
  const w = mount(TeamDetail, { attachTo: document.body, global: { stubs: { RouterLink: true, TeamCounts: true } } })
  await flushPromises()
  await w.get('[data-testid=team-edit]').trigger('click')
  await flushPromises()
  return w
}

const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null

describe('Team detail editor', () => {
  it('a host who manages the team may edit it; one who does not, may not', async () => {
    admin.value = false
    get.mockReset().mockImplementation(routeGet)
    let w = mount(TeamDetail, { attachTo: document.body, global: { stubs: { RouterLink: true, TeamCounts: true } } })
    await flushPromises()
    expect(q('[data-testid=team-edit]')).not.toBeNull()
    expect(document.body.textContent).toContain('Demo Host Two')
    w.unmount()
    document.body.replaceChildren()
    get.mockImplementation((url: string, params: any) =>
      url === 'frappe.client.get' ? Promise.resolve({ ...team, members: [{ host: 'H1', is_manager: 0 }, { host: 'H2', is_manager: 1 }] }) : routeGet(url, params),
    )
    w = mount(TeamDetail, { attachTo: document.body, global: { stubs: { RouterLink: true, TeamCounts: true } } })
    await flushPromises()
    expect(q('[data-testid=team-edit]')).toBeNull()
    w.unmount()
    document.body.replaceChildren()
  })

  beforeEach(() => {
    get.mockReset().mockImplementation(routeGet)
    post.mockReset().mockImplementation((_u: string, body: any) => Promise.resolve({ ...team, ...body.fieldname }))
  })
  afterEach(() => {
    document.body.replaceChildren()
  })

  it('a team manager sees the members read-only, a plain note, and saves without members', async () => {
    admin.value = false
    const w = await openEditor()
    expect(q('[data-testid=team-members-readonly]')).not.toBeNull()
    expect(q('[data-testid=team-members-note]')?.textContent).toBe('Only a Scheduler admin can add or remove members or change who is a manager.')
    expect(document.body.textContent).not.toContain('Add a member')
    expect(document.body.querySelectorAll('[data-testid=team-edit-dialog] button').length).toBeGreaterThan(0)
    expect([...document.body.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Remove')).toBe(false)
    expect(pickerCalls()).toHaveLength(0)
    ;(q('[data-testid=team-save]') as HTMLButtonElement).click()
    await flushPromises()
    expect(post).toHaveBeenCalledTimes(1)
    const [url, body] = post.mock.calls[0]
    expect(url).toBe('frappe.client.set_value')
    expect(body).toEqual({ doctype: 'Scheduler Team', name: 'TEAM-1', fieldname: { title: 'Demo Sales', description: '' } })
    w.unmount()
  })

  it('an admin can still change the members', async () => {
    admin.value = true
    const w = await openEditor()
    expect(q('[data-testid=team-members-readonly]')).toBeNull()
    expect([...document.body.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Remove')).toBe(true)
    expect(pickerCalls()).toHaveLength(1)
    expect(pickerCalls()[0][1]).toMatchObject({
      doctype: 'Scheduler Host',
      filters: [['is_active', '=', 1], ['name', 'not in', ['H1', 'H2']]],
      limit_page_length: 20,
    })
    ;(q('[data-testid=team-save]') as HTMLButtonElement).click()
    await flushPromises()
    expect(post.mock.calls[0][1].fieldname.members).toEqual([
      { host: 'H1', is_manager: 1 },
      { host: 'H2', is_manager: 0 },
    ])
    w.unmount()
  })

  it('removing a member asks first (UiAlertDialog, focus on Keep member) and only an admin sees Remove', async () => {
    admin.value = false
    let w = mount(TeamDetail, { attachTo: document.body, global: { stubs: { RouterLink: true, TeamCounts: true } } })
    await flushPromises()
    expect(q('[data-testid^="member-remove-"]')).toBeNull()
    w.unmount()
    document.body.replaceChildren()

    admin.value = true
    post.mockReset().mockImplementation((_u: string, body: any) => Promise.resolve({ ...team, members: body.fieldname.members }))
    w = mount(TeamDetail, { attachTo: document.body, global: { stubs: { RouterLink: true, TeamCounts: true } } })
    await flushPromises()
    ;(q('[data-testid=member-remove-H2]') as HTMLButtonElement).click()
    await flushPromises()
    const dlg = q('[data-testid=member-remove-dialog]')
    expect(dlg?.getAttribute('role')).toBe('alertdialog')
    expect(dlg?.textContent).toContain('Remove Demo Host Two from Demo Sales?')
    expect(post).not.toHaveBeenCalled()
    expect(document.activeElement?.getAttribute('data-testid')).toBe('member-remove-keep')
    ;(q('[data-testid=member-remove-confirm]') as HTMLButtonElement).click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.client.set_value', { doctype: 'Scheduler Team', name: 'TEAM-1', fieldname: { members: [{ host: 'H1', is_manager: 1 }] } })
    expect(q('[data-testid=member-H2]')).toBeNull()
    w.unmount()
  })
})
