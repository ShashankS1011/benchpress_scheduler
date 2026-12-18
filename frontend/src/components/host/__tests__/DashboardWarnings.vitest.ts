// @vitest-environment jsdom
// R-05, R-06, R-14: the dashboard warnings, who sees which, and the demo rule (the demo note replaces the email alarm).
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import DashboardWarnings from '../DashboardWarnings.vue'

const show = (props: Record<string, unknown>) =>
  mount(DashboardWarnings, { props: { warnings: [], admin: false, demo: false, ...props }, global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
const ids = (w: ReturnType<typeof show>) => w.findAll('[data-testid$="-banner"], [data-testid=demo-note]').map((e) => e.attributes('data-testid'))

describe('Dashboard warnings', () => {
  it('shows nothing when nothing is wrong', () => {
    expect(show({}).find('[data-testid=dashboard-warnings]').exists()).toBe(false)
  })

  it('tells a host their own calendar must be connected again and links to Integrations', () => {
    const w = show({ warnings: ['calendar_needs_reconnect'], alerts: { calendar_provider: 'Google' } })
    expect(w.get('[data-testid=calendar-banner]').text()).toContain('Connect your Google account again')
    expect(w.get('[data-testid=calendar-banner]').text()).toContain('people can book times when you are busy')
    expect(w.find('[data-testid=calendar-banner-open]').exists()).toBe(true)
  })

  it('counts failed booking emails; only an admin gets the Activity log link', () => {
    const host = show({ warnings: ['mail_failed'], alerts: { mail_failed: 1 } })
    expect(host.get('[data-testid=mail-failed-banner]').text()).toContain('1 booking email to your invitees was not delivered')
    expect(host.get('[data-testid=mail-failed-banner]').text()).toContain('Waiting for a Scheduler admin in your workspace to check the email account.')
    expect(host.find('[data-testid=mail-failed-open]').exists()).toBe(false)
    const admin = show({ warnings: ['mail_failed'], alerts: { mail_failed: 3 }, admin: true })
    expect(admin.get('[data-testid=mail-failed-banner]').text()).toContain('3 booking emails were not delivered')
    expect(admin.find('[data-testid=mail-failed-open]').exists()).toBe(true)
  })

  it('shows background jobs off and other hosts calendars to an admin only', () => {
    const warnings = ['scheduler_off', 'calendars_need_reconnect']
    const alerts = { calendars_to_reconnect: [{ display_name: 'Demo Host Two', provider: 'Google' }] }
    expect(ids(show({ warnings, alerts }))).toEqual([])
    const w = show({ warnings, alerts, admin: true })
    expect(w.get('[data-testid=scheduler-banner]').text()).toContain('Background jobs are off')
    expect(w.get('[data-testid=calendars-banner]').text()).toContain('1 host must connect their calendar again')
    expect(w.get('[data-testid=calendars-banner]').text()).toContain('Demo Host Two (Google)')
  })

  it('background jobs that are paused: their own words, an admin only; off wins over paused', () => {
    expect(ids(show({ warnings: ['scheduler_paused'] }))).toEqual([])
    const w = show({ warnings: ['scheduler_paused'], admin: true })
    expect(w.get('[data-testid=scheduler-banner]').text()).toContain('Background jobs are paused')
    expect(w.get('[data-testid=scheduler-banner]').text()).toContain('until they start again')
    const both = show({ warnings: ['scheduler_off', 'scheduler_paused'], admin: true })
    expect(both.findAll('[data-testid=scheduler-banner]')).toHaveLength(1)
    expect(both.get('[data-testid=scheduler-banner]').text()).toContain('Background jobs are off')
  })

  it('background jobs that do not run (workers down): an admin only; paused and off win', () => {
    expect(ids(show({ warnings: ['jobs_stalled'] }))).toEqual([])
    const w = show({ warnings: ['jobs_stalled'], admin: true })
    expect(w.get('[data-testid=scheduler-banner]').text()).toContain('Background jobs are not running')
    expect(w.get('[data-testid=scheduler-banner]').text()).toContain('check the background workers')
    const paused = show({ warnings: ['scheduler_paused', 'jobs_stalled'], admin: true })
    expect(paused.get('[data-testid=scheduler-banner]').text()).toContain('Background jobs are paused')
  })

  it('email not set up: staff get Set up email (Settings > Email, never Desk), a client admin writes to Benchpress, a host asks the site manager', () => {
    const host = show({ warnings: ['email_not_set_up'] })
    expect(host.get('[data-testid=email-banner]').text()).toContain('Waiting for a Scheduler admin in your workspace to set up email.')
    expect(host.find('[data-testid=email-banner-open]').exists()).toBe(false)
    const admin = show({ warnings: ['email_not_set_up'], admin: true })
    expect(admin.get('[data-testid=email-banner]').text()).toContain('Write to your site administrator')
    expect(admin.find('[data-testid=email-banner-open]').exists()).toBe(false)
    const staff = show({ warnings: ['email_not_set_up'], admin: true, staff: true })
    expect(staff.get('[data-testid=email-banner-open]').text()).toBe('Set up email')
    expect(staff.get('[data-testid=email-banner]').text()).toContain('Settings, Email')
    expect(staff.html()).not.toContain('/app/')
  })

  it('demo site: the demo note replaces the email alarm, other warnings still show', () => {
    expect(ids(show({ warnings: ['email_not_set_up'] }))).toEqual(['email-banner'])
    expect(ids(show({ warnings: ['email_not_set_up', 'mail_failed'], alerts: { mail_failed: 2 }, demo: true }))).toEqual(['mail-failed-banner', 'demo-note'])
  })

  it('only the email alarm is an alert; the other warnings are status messages', () => {
    const w = show({ warnings: ['email_not_set_up', 'calendar_needs_reconnect', 'mail_failed', 'scheduler_off'], alerts: { mail_failed: 1, calendar_provider: 'Google' }, admin: true })
    expect(w.findAll('[role=alert]').map((e) => e.attributes('data-testid'))).toEqual(['email-banner'])
  })
})
