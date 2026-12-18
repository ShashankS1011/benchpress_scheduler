// @vitest-environment jsdom
// R-05, R-06, R-14: the admin health panel on Integrations says what is broken in plain words.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a) } }))
const role = { systemManager: false }
vi.mock('@/stores/session', () => ({ isSystemManager: () => role.systemManager }))
import HealthPanel from '../HealthPanel.vue'

const good = {
  email_ready: true,
  scheduler_enabled: true,
  mail_failed_7d: 0,
  mail_waiting: 0,
  calendars_to_reconnect: [],
  queued_jobs: 0,
  failed_jobs_24h: 0,
  demo_mode: false,
  host_name_set: true,
  link_base_url: 'https://book.example.com',
}
const show = async (health: Record<string, unknown>) => {
  get.mockResolvedValue({ ...good, ...health })
  const w = mount(HealthPanel, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return w
}
const ok = (w: Awaited<ReturnType<typeof show>>, key: string) => w.get(`[data-testid=health-${key}]`).attributes('data-ok')

describe('Health panel', () => {
  beforeEach(() => {
    get.mockReset()
    role.systemManager = false
  })

  it('all good', async () => {
    const w = await show({})
    expect(get).toHaveBeenCalledWith('admin.get_health')
    expect(w.get('[data-testid=health-summary]').text()).toBe('All good')
    expect(['email', 'scheduler', 'mail', 'calendars', 'links'].map((k) => ok(w, k))).toEqual(['1', '1', '1', '1', '1'])
    expect(w.get('[data-testid=health-links]').text()).toBe('Links in emails use https://book.example.com')
    // 48 M9: the row says what is known (nothing failed), never that mail was delivered.
    expect(w.get('[data-testid=health-mail]').text()).toBe('No booking email failed in the last 7 days')
    expect(w.text()).not.toMatch(/delivered|work\b/)
  })

  it('a Scheduler Admin reads the missing host_name in plain words: no setting name, no command', async () => {
    const w = await show({ host_name_set: false, link_base_url: 'http://scheduler.example.com:8000' })
    expect(w.get('[data-testid=health-summary]').text()).toBe('1 problem')
    expect(ok(w, 'links')).toBe('0')
    const text = w.get('[data-testid=health-links]').text()
    expect(text).toContain('Links in emails point to http://scheduler.example.com:8000.')
    expect(text).toContain("Ask your site administrator to set the site's web address.")
    expect(text).not.toMatch(/host_name|bench|set-config/)
  })

  it('a System Manager also gets the setting name and the command', async () => {
    role.systemManager = true
    const w = await show({ host_name_set: false, link_base_url: 'http://scheduler.example.com:8000' })
    expect(ok(w, 'links')).toBe('0')
    const text = w.get('[data-testid=health-links]').text()
    expect(text).toContain('Links in emails use http://scheduler.example.com:8000 because the site has no host_name')
    expect(text).toContain('bench --site your-site set-config host_name https://book.example.com')
    expect(text).not.toContain('Ask your site administrator')
  })

  it('background jobs that are switched on but paused are a problem, not running', async () => {
    const w = await show({ scheduler_enabled: true, scheduler_paused: true })
    expect(w.get('[data-testid=health-summary]').text()).toBe('1 problem')
    expect(ok(w, 'scheduler')).toBe('0')
    const text = w.get('[data-testid=health-scheduler]').text()
    expect(text).toContain('Background jobs are paused')
    expect(text).not.toContain('running')
    expect(text).toContain('until they start again')
  })

  it('switched off wins over paused; running needs on and not paused', async () => {
    const off = await show({ scheduler_enabled: false, scheduler_paused: false })
    expect(off.get('[data-testid=health-scheduler]').text()).toContain('Background jobs are off')
    const running = await show({ scheduler_enabled: true, scheduler_paused: false })
    expect(running.get('[data-testid=health-scheduler]').text()).toBe('Background jobs are running')
    expect(ok(running, 'scheduler')).toBe('1')
  })

  it('background jobs that are on but never run are a problem: ask about the workers', async () => {
    const w = await show({ scheduler_enabled: true, scheduler_paused: false, jobs_stalled: true })
    expect(ok(w, 'scheduler')).toBe('0')
    const text = w.get('[data-testid=health-scheduler]').text()
    expect(text).toContain('Background jobs are not running')
    expect(text).toContain('check the background workers')
  })

  it('a server that does not send the link keys yet shows no warning', async () => {
    const w = await show({ host_name_set: undefined, link_base_url: undefined })
    expect(ok(w, 'links')).toBe('1')
  })

  it('names each problem and what to do', async () => {
    const w = await show({
      email_ready: false,
      scheduler_enabled: false,
      mail_failed_7d: 2,
      calendars_to_reconnect: [{ display_name: 'Demo Host One', provider: 'Google' }],
    })
    expect(w.get('[data-testid=health-summary]').text()).toBe('4 problems')
    expect(w.get('[data-testid=health-email]').text()).toContain('Email is not set up')
    expect(w.get('[data-testid=health-scheduler]').text()).toContain('Background jobs are off')
    expect(w.get('[data-testid=health-mail]').text()).toContain('2 booking emails were not delivered in the last 7 days')
    expect(w.find('[data-testid=health-open-log]').exists()).toBe(true)
    expect(w.get('[data-testid=health-calendars]').text()).toContain('Demo Host One (Google)')
  })

  it('mail waiting for more than an hour is a problem; a demo site counts as email set up', async () => {
    const w = await show({ email_ready: false, demo_mode: true, mail_waiting: 1 })
    expect(ok(w, 'email')).toBe('1')
    expect(w.get('[data-testid=health-mail]').text()).toContain('1 booking email has waited more than an hour')
    expect(w.find('[data-testid=health-open-log]').exists()).toBe(false)
  })
})
