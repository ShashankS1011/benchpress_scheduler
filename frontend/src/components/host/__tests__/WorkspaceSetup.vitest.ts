// @vitest-environment jsdom
// T-26: "Set up the workspace" (admin), "Workspace is ready" with "What hosts do next", and the host's "Waiting for your
// admin" notices (44-ux-spec.md sections 3.1 to 3.5). No admin is named anywhere (plan 40 D-30).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'

vi.mock('@/stores/session', () => ({ session: { user: 'demo.admin@example.com', fullName: 'Demo Admin' } }))
vi.mock('@/stores/branding', () => ({ orgName: () => 'Demo Co' }))

import WorkspaceSetup from '../WorkspaceSetup.vue'
import DashboardWarnings from '../DashboardWarnings.vue'
import type { SetupStep, WorkspaceState } from '@/stores/setup'

const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { template: '<div />' } }] })
const __ = (s: string, a?: unknown[]) => (a || []).reduce<string>((t, v, i) => t.replace(`{${i}}`, String(v)), s)
const global = { plugins: [router], mocks: { __ } }

const step = (key: SetupStep['key'], done: boolean, required: boolean, by: SetupStep['by'], can_do: boolean, detail = {}): SetupStep => ({
  key,
  done,
  required,
  by,
  can_do,
  detail,
})
// The demo story state (reset plus default_branding): email done, no keys, default branding, hosts and a team.
const story = (): WorkspaceState => ({
  ready: false,
  steps: [
    step('email', true, true, 'system_manager', false, { account: 'Demo outbox' }),
    step('integrations', false, false, 'system_manager', false, { google: false }),
    step('branding', false, true, 'scheduler_admin', true),
    step('people', true, true, 'scheduler_admin', true, { hosts: 4, invited: 2 }),
    step('teams', true, false, 'scheduler_admin', true, { teams: 1 }),
  ],
})
const show = (workspace: WorkspaceState) => mount(WorkspaceSetup, { props: { workspace }, global, attachTo: document.body })

describe('Set up the workspace', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('shows the five steps in the server order on a stepper, with the line for admins', () => {
    const w = show(story())
    const block = w.get('[data-testid=setup-checklist]')
    expect(block.text()).toContain('Set up the workspace')
    expect(block.text()).toContain('You do these steps first. Hosts can then do theirs.')
    expect(w.get('[data-testid=setup-progress]').text()).toBe('2 of 3 required steps done')
    const rows = w.findAll('[data-testid^=setup-step-]')
    expect(rows.map((r) => r.attributes('data-testid'))).toEqual(['email', 'integrations', 'branding', 'people', 'teams'].map((k) => 'setup-step-' + k))
    expect(rows.map((r) => r.attributes('data-state'))).toEqual(['done', 'skipped', 'todo', 'done', 'done'])
    expect(w.find('ol').exists()).toBe(true)
  })

  it('email reads done with the account; integrations skipped and names who adds the keys; branding one action', () => {
    const w = show(story())
    const email = w.get('[data-testid=setup-step-email]')
    expect(email.text()).toContain('Done')
    expect(email.text()).toContain('Booking emails go out from Demo outbox.')
    expect(email.find('[data-testid^=setup-action-]').exists()).toBe(false)

    const keys = w.get('[data-testid=setup-step-integrations]')
    expect(keys.text()).toContain('Skipped')
    expect(keys.text()).toContain('Optional')
    expect(keys.text()).toContain('A System Manager adds the Google keys.')
    expect(keys.text()).toContain('Who: System Manager (Benchpress support on a hosted site)')
    expect(keys.find('[data-testid=setup-copy-request-integrations]').exists()).toBe(true)
    expect(keys.find('[data-testid=setup-action-integrations]').exists()).toBe(false)

    const brand = w.get('[data-testid=setup-step-branding]')
    expect(brand.text()).toContain('To do')
    const actions = brand.findAll('a, button')
    expect(actions).toHaveLength(1)
    expect(actions[0].attributes('data-testid')).toBe('setup-action-branding')
    expect(actions[0].attributes('href')).toBe('/branding')
    expect(actions[0].text()).toContain('Open Branding')
    expect(w.get('[data-testid=setup-step-people]').text()).toContain('4 hosts')
    expect(w.get('[data-testid=setup-step-people]').text()).toContain('2 invited, not signed in yet')
    expect(w.get('[data-testid=setup-step-teams]').text()).toContain('1 team')
  })

  it('only the first required step that is not done has the primary action', () => {
    const ws = story()
    ws.steps[0] = step('email', false, true, 'system_manager', true, { account: '' })
    const w = show(ws)
    const email = w.get('[data-testid=setup-action-email]')
    expect(email.get('[data-testid=email-banner-open]').attributes('href')).toContain('settings=email')
    expect(email.get('[data-testid=email-banner-open]').text()).toBe('Set up email')
    expect(email.get('[data-testid=email-banner-open]').attributes('class')).toContain('bg-accent')
    expect(w.get('[data-testid=setup-action-branding]').attributes('class')).not.toContain('bg-accent')
    expect(w.get('[data-testid=setup-step-email]').text()).toContain('Who: System Manager (you)')
  })

  it('Copy request puts the message on the clipboard and says so on the button', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.assign(navigator, { clipboard: { writeText } })
    const w = show(story())
    await w.get('[data-testid=setup-copy-request-integrations]').trigger('click')
    await flushPromises()
    expect(writeText.mock.calls[0][0]).toContain('needs Google keys so hosts can connect their calendars')
    expect(w.get('[data-testid=setup-copy-request-integrations]').text()).toContain('Request copied')
    expect(w.get('[data-testid=setup-copy-result-integrations]').text()).toBe('Send it to your System Manager or to Benchpress support.')
  })

  it('collapses to Workspace is ready; What hosts do next opens a drawer, not a route', async () => {
    const ws = story()
    ws.steps[2] = step('branding', true, true, 'scheduler_admin', true)
    ws.ready = true
    const w = show(ws)
    expect(w.find('[data-testid=setup-checklist]').exists()).toBe(false)
    expect(w.get('[data-testid=setup-ready]').text()).toContain('Workspace is ready')
    const path = router.currentRoute.value.fullPath
    await w.get('[data-testid=hosts-next-open]').trigger('click')
    // the drawer is loaded when first opened
    await vi.waitFor(() => expect(document.body.querySelector('[data-testid=hosts-next-drawer]')).not.toBeNull())
    const drawer = document.body.querySelector('[data-testid=hosts-next-drawer]')
    expect(drawer?.getAttribute('role')).toBe('dialog')
    expect(drawer?.textContent).toContain('Set their weekly hours, in Availability.')
    expect(router.currentRoute.value.fullPath).toBe(path)
  })

  it('Hide is remembered in this browser', async () => {
    const ws = { ...story(), ready: true }
    const w = show(ws)
    await w.get('[data-testid=setup-ready-hide]').trigger('click')
    expect(w.find('[data-testid=setup-ready]').exists()).toBe(false)
    expect(show(ws).find('[data-testid=setup-ready]').exists()).toBe(false)
  })

  it('names nobody: no admin name or address in any setup words', () => {
    const html = show(story()).html()
    expect(html).not.toContain('Demo Admin')
    expect(html).not.toContain('demo.admin@')
  })
})

describe('Waiting for your admin (host)', () => {
  const warn = (props: Record<string, unknown>) =>
    mount(DashboardWarnings, { props: { warnings: [], admin: false, demo: false, ...props }, global })

  it('renders one notice per waiting_on key with the waiting line and what it means now', () => {
    const w = warn({
      warnings: ['email_not_set_up', 'mail_failed'],
      alerts: { mail_failed: 2 },
      waiting: [
        { key: 'email', by: 'system_manager' },
        { key: 'calendar_keys', by: 'system_manager' },
        { key: 'mail_failed', by: 'scheduler_admin' },
      ],
    })
    const keys = w.get('[data-testid=waiting-admin-calendar_keys]').text()
    expect(keys).toContain('Waiting for your admin')
    expect(keys).toContain('Waiting for a Scheduler admin in your workspace to add the Google keys.')
    // Two lines, the keys named once (47-finish-review host 6): what is waiting, then what works now.
    expect(keys).toContain('Until then you cannot connect your calendar. Jitsi video links work now.')
    expect(keys.match(/Google keys/g)).toHaveLength(1)
    expect(w.get('[data-testid=email-banner] [data-testid=waiting-admin-email]').text()).toContain('Until then, booking confirmations and reminders are not sent.')
    expect(w.get('[data-testid=mail-failed-banner] [data-testid=waiting-admin-mail_failed]').text()).toContain(
      'In the last 7 days, 2 booking emails to your invitees were not delivered.',
    )
    expect(w.html()).not.toContain('Demo Admin')
    expect(w.find('a[href^="/app/"]').exists()).toBe(false)
  })

  it('an admin gets no waiting notices, and no email notice while the setup block shows the email step', () => {
    const w = warn({ admin: true, staff: true, warnings: ['email_not_set_up'], waiting: [{ key: 'calendar_keys', by: 'system_manager' }], setupEmail: true })
    expect(w.find('[data-testid^=waiting-admin-]').exists()).toBe(false)
    expect(w.find('[data-testid=email-banner]').exists()).toBe(false)
  })
})
