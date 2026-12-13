// @vitest-environment jsdom
// R-07, R-08: a host whose sign-in is off is marked; switching off a host with bookings to come asks first and says
// those bookings stay.
// T-29 (ux spec 44 sections 3.6, 6.8, 9 row 6): the admin note, the invite dialog, the invited state from
// admin.list_invite_states, Resend, and the five states plus ready. Invitations are Frappe's User Invitation: invite,
// resend and cancel go through frappe-ui's createResource, whose calls land in the `post` mock by method.
// Markup-only edits to the three tests above: none (the switch-off dialog is now a UiAlertDialog with the same test ids).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
const post = vi.fn()
const success = vi.fn()
const warning = vi.fn()
const loadSetup = vi.fn()
const pendingRows: any[] = []
let emailMissing = false
vi.mock('@/stores/setup', () => ({ loadSetup: (...a: any[]) => loadSetup(...a), isWaitingOn: (key: string) => key === 'email' && emailMissing }))
vi.mock('frappe-ui', () => ({ createResource: (o: { url: string }) => ({ submit: (p: any) => frappeCall(o.url, p) }) }))
function frappeCall(url: string, params: any) {
  if (url === 'frappe.client.get_list') return Promise.resolve([])
  if (url === 'frappe.core.api.user_invitation.get_pending_invitations') return Promise.resolve([...pendingRows])
  return post(url, params)
}
const INVITE = 'frappe.core.api.user_invitation.invite_by_email'
const SWITCH = { doctype: 'Scheduler Host', name: 'H1', fieldname: 'is_active', value: 0 }
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) }, ApiError: class extends Error {} }))
vi.mock('@/lib/toast', () => ({ toast: { success: (...a: any[]) => success(...a), error: vi.fn(), warning: (...a: any[]) => warning(...a) } }))
import People from './People.vue'

const row = (over: Record<string, unknown>) => ({ name: 'H1', user: 'one@example.com', display_name: 'Demo Host One', slug: 'one', timezone: 'UTC', is_active: 1, user_enabled: 1, upcoming: 0, teams: [], ...over })
const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null

async function page(rows: any[]) {
  get.mockResolvedValue(rows)
  const w = mount(People, { attachTo: document.body })
  await flushPromises()
  return w
}

describe('People', () => {
  beforeEach(() => {
    get.mockReset()
    success.mockReset()
    post.mockReset().mockImplementation((_u: string, b: any) => Promise.resolve({ ...row({}), is_active: b.value }))
  })
  afterEach(() => document.body.replaceChildren())

  it('marks a host whose sign-in is off', async () => {
    await page([row({ user: 'gone@example.com', user_enabled: 0 }), row({ name: 'H2', user: 'here@example.com' })])
    expect(q('[data-testid="signin-off-gone@example.com"]')?.textContent).toContain('Sign-in off')
    expect(q('[data-testid="signin-off-here@example.com"]')).toBeNull()
  })

  it('asks before switching off a host with upcoming bookings, and says they stay', async () => {
    await page([row({ upcoming: 2 })])
    q('[data-testid="active-one@example.com"]')!.click()
    await flushPromises()
    expect(post).not.toHaveBeenCalled()
    expect(q('[data-testid=switch-off-upcoming]')?.textContent).toContain('Their 2 upcoming bookings stay: invitees can still reschedule or cancel them.')
    q('[data-testid=switch-off-confirm]')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.client.set_value', SWITCH)
    expect(success.mock.calls[0][0]).toContain('Demo Host One is off.')
    expect(success.mock.calls[0][0]).toContain('2 upcoming bookings stay')
  })

  it('switches off at once when nothing is booked', async () => {
    post.mockResolvedValue({ ...row({}), is_active: 0, upcoming: 0 })
    await page([row({})])
    q('[data-testid="active-one@example.com"]')!.click()
    await flushPromises()
    expect(q('[data-testid=switch-off-dialog]')).toBeNull()
    expect(post).toHaveBeenCalledWith('frappe.client.set_value', SWITCH)
  })
})

// T-29 below: list_hosts and list_invite_states answered by method name.
const invite = (over: Record<string, unknown>) => ({ name: 'H1', signed_in: 1, invited_at: null, can_resend: 0, ...over })
const fail = (status: number, code: string | null = null, message = '') => Object.assign(new Error(message || 'x'), { status, code, data: {}, messages: message ? [message] : [] })
async function people(hosts: any, states: any[] = []) {
  get.mockImplementation((url: string) => {
    if (url === 'admin.list_hosts') return hosts instanceof Error ? Promise.reject(hosts) : Promise.resolve(hosts)
    if (url === 'admin.list_invite_states') return Promise.resolve(states)
    return Promise.resolve(null)
  })
  const w = mount(People, { attachTo: document.body, global: { stubs: { RouterLink: true } } })
  await flushPromises()
  return w
}
function type(testid: string, value: string) {
  const el = q(`[data-testid="${testid}"]`) as HTMLInputElement
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
}
async function submitInvite() {
  q('[data-testid=invite-form]')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }))
  await flushPromises()
}

describe('People (T-29)', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    success.mockReset()
    warning.mockReset()
    loadSetup.mockReset()
    pendingRows.length = 0
    emailMissing = false
  })
  afterEach(() => document.body.replaceChildren())

  it('says under the title that the admin sets this up for the workspace (ADM-06)', async () => {
    await people([row({})])
    expect(q('[data-testid=people-note]')?.textContent).toContain('You set this up for the whole workspace.')
    expect(q('[data-testid=invite-open]')?.textContent).toContain('Invite host')
  })

  it('shows the invited state from list_invite_states, inside the person row', async () => {
    await people(
      [row({}), row({ name: 'H2', user: 'new@example.com', display_name: 'Demo Host Four' })],
      [invite({}), invite({ name: 'H2', signed_in: 0, invited_at: '2026-12-11 09:00:00', can_resend: 1 })],
    )
    expect(q('[data-testid="person-new@example.com"] [data-testid=invite-state-H2]')?.textContent).toContain('Invited, not signed in yet')
    expect(q('[data-testid=invite-state-H1]')).toBeNull()
    expect(q('[data-testid=invite-resend-H1]')).toBeNull()
    expect(q('[data-testid=invite-resend-H2]')?.getAttribute('aria-label')).toBe('Resend the invite to Demo Host Four')
  })

  it('hides Resend when can_resend is 0', async () => {
    await people([row({ name: 'H2' })], [invite({ name: 'H2', signed_in: 0, invited_at: '2026-12-11 09:00:00', can_resend: 0 })])
    expect(q('[data-testid=invite-state-H2]')).not.toBeNull()
    expect(q('[data-testid=invite-resend-H2]')).toBeNull()
  })

  it('Resend sends a fresh invitation to a host who never signed in, and says so', async () => {
    await people([row({ name: 'H2' })], [invite({ name: 'H2', signed_in: 0, invited_at: '2026-12-11 09:00:00', can_resend: 1, invitation: '' })])
    post.mockResolvedValue({ invited_emails: ['one@example.com'] })
    q('[data-testid=invite-resend-H2]')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith(INVITE, expect.objectContaining({ emails: 'one@example.com', roles: ['Scheduler Host'], app_name: 'benchpress_scheduler', host_full_name: 'Demo Host One' }))
    expect(q('[data-testid=invite-resent-H2]')?.textContent).toBe('Invitation sent again.')
    expect(q('[data-testid=invite-resent-H2]')?.getAttribute('role')).toBe('status')
    expect(success).not.toHaveBeenCalled()
  })

  it('Resend sends their pending invitation again; too many resends say to wait', async () => {
    await people([row({ name: 'H2' })], [invite({ name: 'H2', signed_in: 0, invited_at: '2026-12-11 09:00:00', can_resend: 1, invitation: 'UI-1' })])
    post.mockResolvedValue(null)
    q('[data-testid=invite-resend-H2]')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.core.api.user_invitation.resend_invitation', { name: 'UI-1', app_name: 'benchpress_scheduler' })
    post.mockRejectedValue(fail(429, null, 'You hit the rate limit because of too many requests.'))
    q('[data-testid=invite-resend-H2]')!.click()
    await flushPromises()
    const line = q('[data-testid=invite-resend-error-H2]')
    expect(line?.textContent).toBe('Too many requests. Wait a moment and try again.')
    expect(line?.getAttribute('role')).toBe('alert')
  })

  it('lists pending host invitations (not those who already have a host profile); Resend, and Cancel after asking', async () => {
    pendingRows.push(
      { name: 'UI-1', email: 'new@example.com', roles: ['Scheduler Host'] },
      { name: 'UI-2', email: 'one@example.com', roles: ['Scheduler Host'] },
      { name: 'UI-3', email: 'boss@example.com', roles: ['Scheduler Admin'] },
    )
    await people([row({})])
    expect(q('[data-testid="invitation-new@example.com"]')?.textContent).toContain('Invited, not accepted yet')
    expect(q('[data-testid="invitation-one@example.com"]')).toBeNull()
    expect(q('[data-testid="invitation-boss@example.com"]')).toBeNull()
    post.mockResolvedValue(null)
    q('[data-testid=invitation-resend-UI-1]')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.core.api.user_invitation.resend_invitation', { name: 'UI-1', app_name: 'benchpress_scheduler' })
    expect(q('[data-testid=invitation-resent-UI-1]')?.textContent).toBe('Invitation sent again.')
    q('[data-testid=invitation-cancel-UI-1]')!.click()
    await flushPromises()
    expect(post).not.toHaveBeenCalledWith('frappe.core.api.user_invitation.cancel_invitation', expect.anything())
    q('[data-testid=invitation-cancel-confirm]')!.click()
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.core.api.user_invitation.cancel_invitation', { name: 'UI-1', app_name: 'benchpress_scheduler' })
    expect(q('[data-testid=people-invitations]')).toBeNull()
  })

  it('invite dialog: Full name then Email; an empty submit sends nothing and says what to fix', async () => {
    await people([row({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    const inputs = [...document.body.querySelectorAll('[data-testid=invite-dialog] input')].map((i) => i.getAttribute('data-testid'))
    expect(inputs.indexOf('invite-name')).toBeLessThan(inputs.indexOf('invite-email'))
    await submitInvite()
    expect(post).not.toHaveBeenCalled()
    expect(q('[data-testid=invite-name-error]')?.textContent).toContain('Enter their full name.')
    expect(q('[data-testid=invite-email-error]')?.textContent).toContain('Enter an email address like name@example.com.')
    expect(q('[data-testid=invite-name]')?.getAttribute('aria-describedby')).toBeTruthy()
  })

  it('invite: the server refusal shows by its field and typed values stay', async () => {
    await people([row({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    type('invite-name', 'Demo Host Four')
    type('invite-email', 'demo.host4@example.com')
    await flushPromises()
    post.mockRejectedValue(Object.assign(fail(417, 'INVALID', 'Check the fields.'), { data: { fields: { email: 'Enter a valid email address.' } } }))
    await submitInvite()
    expect(post).toHaveBeenCalledWith(INVITE, expect.objectContaining({ emails: 'demo.host4@example.com', roles: ['Scheduler Host'], host_full_name: 'Demo Host Four' }))
    expect(q('[data-testid=invite-email-error]')?.textContent).toContain('Enter a valid email address.')
    expect((q('[data-testid=invite-name]') as HTMLInputElement).value).toBe('Demo Host Four')
    expect((q('[data-testid=invite-email]') as HTMLInputElement).value).toBe('demo.host4@example.com')
    expect(q('[data-testid=invite-dialog]')).not.toBeNull()
  })

  it('after Invite the dialog closes and the invitation reads Invited, not accepted yet, with no success toast', async () => {
    await people([row({})], [invite({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    type('invite-name', 'Demo Host Four')
    type('invite-email', 'demo.host4@example.com')
    await flushPromises()
    post.mockImplementation(() => {
      pendingRows.push({ name: 'UI-4', email: 'demo.host4@example.com', roles: ['Scheduler Host'] })
      return Promise.resolve({ invited_emails: ['demo.host4@example.com'] })
    })
    await submitInvite()
    expect(q('[data-testid=invite-dialog]')).toBeNull()
    expect(q('[data-testid="invitation-demo.host4@example.com"]')?.textContent).toContain('Invited, not accepted yet')
    expect(success).not.toHaveBeenCalled()
    expect(warning).not.toHaveBeenCalled()
    expect(loadSetup).toHaveBeenCalled()
  })

  it('invites several people at once: "Name <email>" or an email alone, commas or lines; bad lines stay (owner, 12 Dec 2026)', async () => {
    await people([row({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    const toggle = q('[data-testid=invite-mode]') as HTMLButtonElement
    toggle.click()
    await flushPromises()
    const box = q('[data-testid=invite-many] textarea, textarea[data-testid=invite-many]') as HTMLTextAreaElement
    box.value = 'Priya Nair <priya@example.com>, tom.becker@example.com\nnot-an-email'
    box.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    expect(q('[data-testid=invite-send]')!.textContent).toContain('Send 2 invites')
    post.mockImplementation((_u: string, b: any) => Promise.resolve({ invited_emails: [b.emails] }))
    await submitInvite()
    const invites = post.mock.calls.filter((c) => c[0] === INVITE).map((c) => [c[1].host_full_name, c[1].emails])
    expect(invites).toEqual([
      ['Priya Nair', 'priya@example.com'],
      ['Tom Becker', 'tom.becker@example.com'],
    ])
    expect(q('[data-testid=invite-many-result]')!.textContent).toContain('not-an-email')
    expect((q('[data-testid=invite-many] textarea, textarea[data-testid=invite-many]') as HTMLTextAreaElement).value).toBe('not-an-email')
  })

  it('sends no invitation while outgoing email is not set up, and says so', async () => {
    emailMissing = true
    await people([row({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    expect(q('[data-testid=invite-email-missing]')?.textContent).toContain('Outgoing email is not set up yet, so no invitation can be sent.')
    expect(q('[data-testid=invite-send]')?.hasAttribute('disabled') || q('[data-testid=invite-send]')?.getAttribute('aria-disabled') === 'true').toBe(true)
    type('invite-name', 'Demo Host Four')
    type('invite-email', 'demo.host4@example.com')
    await flushPromises()
    await submitInvite()
    expect(post).not.toHaveBeenCalled()
  })

  it('an address already invited or already a host is not invited again, and the dialog says why', async () => {
    await people([row({})])
    q('[data-testid=invite-open]')!.click()
    await flushPromises()
    type('invite-name', 'Demo Host One')
    type('invite-email', 'one@example.com')
    await flushPromises()
    await submitInvite()
    expect(post).not.toHaveBeenCalled()
    expect(q('[data-testid=invite-error]')?.textContent).toBe('one@example.com is already a host.')
    type('invite-email', 'demo.host4@example.com')
    await flushPromises()
    post.mockResolvedValue({ invited_emails: [], pending_invite_emails: ['demo.host4@example.com'] })
    await submitInvite()
    expect(q('[data-testid=invite-error]')?.textContent).toBe('demo.host4@example.com already has an invitation waiting. Send it again from the list.')
    expect(q('[data-testid=invite-dialog]')).not.toBeNull()
  })

  it('switch-off asks through an alert dialog with the safe button "Keep on"; a refusal stays in the dialog', async () => {
    await people([row({ upcoming: 1 })])
    q('[data-testid="active-one@example.com"]')!.click()
    await flushPromises()
    const dlg = q('[data-testid=switch-off-dialog]')
    expect(dlg?.getAttribute('role')).toBe('alertdialog')
    expect(q('[data-testid=switch-off-keep]')?.textContent).toContain('Keep on')
    post.mockRejectedValue(fail(500, null, 'Server is busy.'))
    q('[data-testid=switch-off-confirm]')!.click()
    await flushPromises()
    expect(q('[data-testid=switch-off-error]')?.textContent).toContain('Not saved.')
    expect(q('[data-testid=switch-off-dialog]')).not.toBeNull()
  })

  it('five states plus ready', async () => {
    await people([])
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('empty')
    expect(q('[data-testid=people-empty]')?.textContent).toContain('No hosts yet')
    document.body.replaceChildren()

    await people(fail(500, null, ''))
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('error')
    expect(q('[data-testid=people-state]')?.textContent).toContain('People did not load')
    document.body.replaceChildren()

    await people(fail(403))
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('forbidden')
    expect(q('[data-testid=people-state]')?.textContent).toContain('You cannot see this')
    document.body.replaceChildren()

    await people(fail(0))
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('offline')
    expect(q('[data-testid=people-state]')?.textContent).toContain('You are offline')
    document.body.replaceChildren()

    await people([row({})])
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('ready')
    expect(q('[data-testid=people-list]')).not.toBeNull()
    document.body.replaceChildren()

    get.mockImplementation(() => new Promise(() => {}))
    mount(People, { attachTo: document.body })
    await flushPromises()
    expect(q('[data-testid=people-state]')?.getAttribute('data-state')).toBe('loading')
    expect(q('[data-testid=people-state]')?.getAttribute('aria-busy')).toBe('true')
  })
})
