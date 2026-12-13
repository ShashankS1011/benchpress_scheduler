// @vitest-environment jsdom
// Wording fixes from the user-guide build report (section 6): plural counts, current zone names, the plain
// Google card for a Scheduler Admin, team owners a user may pick, and the reminder limit.
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { plural } from '@/i18n'
import { browserZone, canonicalZone, zoneOptions } from '@/lib/zones'
import { badgeOf, lineOf, plainBadge, plainLine, type Card } from '@/components/host/integrations/state'
import { blankForm, ownableTeams } from '@/components/host/eventtype/model'

vi.mock('@/api', () => ({ api: { get: vi.fn(), post: vi.fn() }, ApiError: class extends Error {} }))

describe('plural', () => {
  it('picks the form by count', () => {
    expect(plural(1, '{0} booking', '{0} bookings')).toBe('1 booking')
    expect(plural(0, '{0} booking', '{0} bookings')).toBe('0 bookings')
    expect(plural(2, '{0} question before booking', '{0} questions before booking')).toBe('2 questions before booking')
    expect(plural(1, '{0} question before booking', '{0} questions before booking')).toBe('1 question before booking')
    expect(plural(3000, '{0} booking', '{0} bookings', '3,000')).toBe('3,000 bookings')
  })
})

describe('time zone names', () => {
  it('maps old aliases to the current IANA name and leaves others alone', () => {
    expect(canonicalZone('Asia/Calcutta')).toBe('Asia/Kolkata')
    expect(canonicalZone('Europe/Kiev')).toBe('Europe/Kyiv')
    expect(canonicalZone('Europe/Berlin')).toBe('Europe/Berlin')
    expect(canonicalZone('UTC')).toBe('UTC')
  })
  it('the host zone list has no old alias and Kolkata once, found by "India" and "Calcutta"', () => {
    const opts = zoneOptions()
    const values = opts.map((o) => o.value)
    expect(values).not.toContain('Asia/Calcutta')
    expect(values.filter((v) => v === 'Asia/Kolkata').length).toBe(1)
    const k = opts.find((o) => o.value === 'Asia/Kolkata')!
    expect(k.label).toBe('Asia/Kolkata')
    expect(k.keywords).toMatch(/India/)
    expect(k.keywords).toMatch(/Calcutta/)
  })
  it('the browser zone is reported with its current name', () => {
    const spy = vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({ timeZone: 'Asia/Calcutta' } as any)
    expect(browserZone()).toBe('Asia/Kolkata')
    spy.mockRestore()
  })
})

const card = (o: Partial<Card> = {}): Card => ({ provider: 'google', scope: 'workspace', parts: ['calendar'], state: 'not_configured', account_label: '', verified_at: null, reason: '', redirect_uris: ['https://x/y'], notes: 'Not yet tested with a real Google account.', ...o })

describe('plain Google card for a Scheduler Admin', () => {
  // T-35: ux spec 44 §3 (the Google card, admin who is not a System Manager) replaced the onboarding sentence:
  // the admin now reads "Not configured" and who adds the keys. Only that line may say "keys"; it still names nobody.
  it('says Not configured and who adds the keys, never developer words', () => {
    expect(plainBadge(card()).label).toBe('Not configured')
    expect(plainLine(card())).toBe('A System Manager adds these keys (Benchpress support on a hosted site). Until then hosts see Not configured.')
    expect(plainLine(card({ state: 'not_connected' }))).toBe('Each host connects their own Google account on this page.')
    expect(plainBadge(card({ state: 'connected' })).label).toBe(badgeOf('connected').label)
    for (const s of ['not_configured', 'not_connected', 'connected', 'error', 'needs_reauth']) {
      expect(plainLine(card({ state: s }))).not.toMatch(s === 'not_configured' ? /client|OAuth|redirect|verified/i : /key|client|OAuth|redirect|verified/i)
    }
  })
  it('a host reads no developer words either', () => {
    expect(lineOf(card({ scope: 'host' }), false)).toBe('Not set up for this workspace yet.')
    expect(lineOf(card({ scope: 'host', state: 'not_connected' }), false)).toBe('Sign in to link your account.')
  })
})

describe('team owners', () => {
  it('offers only teams the user may manage', () => {
    const teams = [
      { name: 'T1', title: 'Sales', slug: 'sales', can_manage: true },
      { name: 'T2', title: 'Support', slug: 'support', can_manage: false },
    ]
    expect(ownableTeams(teams).map((t) => t.name)).toEqual(['T1'])
  })
  it('the owner list of the Details tab leaves out a team the user only belongs to', async () => {
    const { default: DetailsTab } = await import('@/components/host/eventtype/DetailsTab.vue')
    const form = reactive(blankForm())
    const w = mount(DetailsTab, {
      attachTo: document.body,
      props: { form, errors: {}, isNew: true, teams: [{ name: 'T2', title: 'Support', slug: 'support', can_manage: false }] },
    })
    // No team the user may use: no hint to pick one, and the team kinds explain why
    expect(w.text()).not.toContain('Pick a team to use round robin or collective.')
    expect(w.text()).toContain('Only a team manager or an admin can make team event types.')
    w.unmount()
  })
  it('a new event type owned by Me: picking Collective makes the team the owner and keeps Collective', async () => {
    const { default: DetailsTab } = await import('@/components/host/eventtype/DetailsTab.vue')
    const form = reactive(blankForm())
    const teams = [{ name: 'T1', title: 'Sales', slug: 'sales', can_manage: true }]
    const w = mount(DetailsTab, { attachTo: document.body, props: { form, errors: {}, isNew: true, teams } })
    expect(form.owner_kind).toBe('Host')
    expect(w.text()).toContain('Uses Team: Sales')
    expect(w.text()).not.toContain('Choose a team as the owner to use this.')
    form.kind = 'Collective'
    await w.vm.$nextTick()
    expect([form.owner_kind, form.team, form.kind]).toEqual(['Team', 'T1', 'Collective'])
    w.unmount()
  })
  it('an existing event type keeps its owner: the team kinds stay off for one owned by a host', async () => {
    const { default: DetailsTab } = await import('@/components/host/eventtype/DetailsTab.vue')
    const form = reactive(blankForm())
    const teams = [{ name: 'T1', title: 'Sales', slug: 'sales', can_manage: true }]
    const w = mount(DetailsTab, { attachTo: document.body, props: { form, errors: {}, isNew: false, teams } })
    expect(w.text()).not.toContain('Uses Team: Sales')
    form.kind = 'Collective'
    await w.vm.$nextTick()
    expect(form.owner_kind).toBe('Host')
    w.unmount()
  })
})

describe('reminders', () => {
  it('Add reminder stops at 5 with a hint', async () => {
    const { default: DetailsTab } = await import('@/components/host/eventtype/DetailsTab.vue')
    const form = reactive(blankForm())
    form.reminders = []
    const w = mount(DetailsTab, { attachTo: document.body, props: { form, errors: {}, isNew: false, teams: [] } })
    const add = () => w.get('[data-testid="add-reminder"]')
    for (let i = 0; i < 7; i++) await add().trigger('click')
    expect(form.reminders.length).toBe(5)
    expect(add().attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="reminders-max"]').text()).toBe('Up to 5 reminders.')
    form.reminders.pop()
    await w.vm.$nextTick()
    expect(add().attributes('disabled')).toBeUndefined()
    expect(w.find('[data-testid="reminders-max"]').exists()).toBe(false)
    w.unmount()
  })
})
