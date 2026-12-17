// @vitest-environment jsdom
import { describe, expect, it, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { badgeOf, lineOf, plainLine, relativeTime, type Card } from '../state'
import IntegrationCard from '../IntegrationCard.vue'
import ClientForm from '../ClientForm.vue'
import RedirectUris from '../RedirectUris.vue'
import SecretDialog from '../SecretDialog.vue'

const post = vi.fn()
// A plain function for rejections: vitest's spy would track a rejected promise and report it as an unhandled error.
let rejectWith: unknown = null
vi.mock('@/api', () => ({ api: { get: vi.fn(), post: (...a: any[]) => (rejectWith ? Promise.reject(rejectWith) : post(...a)) }, ApiError: class extends Error {} }))

const card = (o: Partial<Card> = {}): Card => ({ provider: 'google', parts: ['calendar', 'meet', 'mail'], state: 'not_configured', account_label: '', verified_at: null, reason: '', redirect_uris: [], notes: '', ...o })

describe('state words', () => {
  it('prints Connected only for state connected', () => {
    for (const s of ['not_configured', 'not_connected', 'needs_reauth', 'error', 'ready', 'weird', '']) expect(badgeOf(s).label).not.toBe('Connected')
    expect(badgeOf('connected').label).toBe('Connected')
    expect(badgeOf('needs_reauth').label).toBe('Sign in again')
  })
  it('lines never say Connected and relative time works', () => {
    for (const s of ['not_configured', 'not_connected', 'needs_reauth', 'error', 'ready']) expect(lineOf(card({ state: s }), true)).not.toMatch(/Connected/)
    expect(lineOf(card({ state: 'not_configured' }), false)).toBe('Not set up for this workspace yet.')
    const now = Date.parse('2026-12-04T10:00:00Z')
    expect(relativeTime('2026-12-04T08:00:00Z', now)).toMatch(/2 hours ago/)
  })
})

describe('components', () => {
  beforeEach(() => post.mockReset())
  it('card badge follows state', () => {
    const w = mount(IntegrationCard, { props: { card: card({ state: 'not_configured' }), isAdmin: true } })
    expect(w.get('[data-testid=card-badge]').text()).toBe('Not configured')
    expect(w.text()).not.toContain('Connected')
  })
  it('client form is write-only and saves the Google client', async () => {
    post.mockResolvedValue(card({ state: 'not_connected' }))
    const w = mount(ClientForm, { props: { card: card({ state: 'not_connected' }) }, attachTo: document.body })
    expect((w.get('[data-testid=client-secret]').element as HTMLInputElement).value).toBe('')
    expect(w.get('[data-testid=client-secret]').attributes('type')).toBe('password')
    await w.get('[data-testid=client-id]').setValue('FAKE-ID')
    await w.get('[data-testid=client-secret]').setValue('FAKE-SECRET')
    await w.get('form').trigger('submit')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('integrations.save_google_client', { client_id: 'FAKE-ID', client_secret: 'FAKE-SECRET' })
    expect((w.get('[data-testid=client-secret]').element as HTMLInputElement).value).toBe('')
    w.unmount()
  })
  it('client form refuses empty fields', async () => {
    const w = mount(ClientForm, { props: { card: card() } })
    await w.get('form').trigger('submit')
    expect(post).not.toHaveBeenCalled()
    expect(w.find('[data-testid=client-error]').exists()).toBe(true)
  })
  // #45: "Sign in with Google" already has a client; the form offers it first and never sends a secret.
  it('client form offers the sign-in client and uses it without sending a secret', async () => {
    const done = card({ state: 'not_connected', client_id: 'FAKE-SIGN-IN.apps.example.com' })
    post.mockResolvedValue(done)
    const w = mount(ClientForm, { props: { card: card({ sign_in_keys: true, sign_in_client_id: 'FAKE-SIGN-IN.apps.example.com' }) }, attachTo: document.body })
    expect(w.get('[data-testid=sign-in-keys]').text()).toContain('FAKE-SIGN-IN.apps.example.com')
    expect(w.get('[data-testid=sign-in-keys]').text()).toContain('Gmail API')
    await w.get('[data-testid=use-sign-in-keys]').trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('integrations.use_sign_in_google_client', {})
    expect(w.emitted('saved')?.[0]).toEqual([done])
    w.unmount()
  })
  it('client form shows no sign-in offer once Google has its own client or without one', () => {
    for (const c of [card(), card({ state: 'not_connected', sign_in_keys: true, sign_in_client_id: 'FAKE-SIGN-IN' })]) {
      expect(mount(ClientForm, { props: { card: c } }).find('[data-testid=sign-in-keys]').exists()).toBe(false)
    }
  })
  it('a Scheduler admin reads that the sign-in keys exist and who can use them', () => {
    expect(plainLine(card({ sign_in_keys: true }))).toBe('Google sign-in on this site already has keys. A System Manager can use them here too.')
  })
  it('lists every redirect address', () => {
    const w = mount(RedirectUris, { props: { heading: 'R', uris: ['https://a/x', 'https://a/y', 'https://a/z'] } })
    expect(w.findAll('[data-testid=redirect-uri]').length).toBe(3)
    expect(w.findAll('[data-testid=copy-redirect]').length).toBe(3)
  })
  it('secret dialog shows the value it is given', async () => {
    mount(SecretDialog, { props: { open: true, secret: 'whsec_FAKE' }, attachTo: document.body })
    await flushPromises()
    expect((document.querySelector('[data-testid=secret-value]') as HTMLInputElement).value).toBe('whsec_FAKE')
  })
})

// T-52 (47 host 3, 48 M7, M8, M16): the review's words, checked on the components.
describe('review fixes', () => {
  it('the Activity log names the service and the event, hides queue ids and an empty Action column', async () => {
    const { default: JobLogTable } = await import('../JobLogTable.vue')
    const row = (o: Record<string, unknown>) => ({ name: 'J' + Math.random(), kind: 'mail', provider: '', action: 'created', booking_uid: 'bk_1', status: 'Sent', reason: '', attempts: 1, response_code: 0, response_excerpt: '', modified: '2026-12-11 10:00:00', ...o })
    const rows = [
      row({ kind: 'calendar', status: 'Skipped', reason: 'host has no calendar connected' }),
      row({ kind: 'calendar', provider: 'Google', status: 'Sent', reason: 'Already in Google Calendar.' }),
      row({ kind: 'webhook', provider: 'webhook', response_code: 200, response_excerpt: 'ok' }),
      row({ kind: 'mail', status: 'Sending', reason: 'waiting for the email server', response_excerpt: 'Email Queue 9igmtlhfhn', audience: 'host' }),
      row({ kind: 'meeting', provider: 'google', response_code: 200, response_excerpt: 'Meet link ready' }),
    ]
    const { createRouter, createMemoryHistory } = await import('vue-router')
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    const w = mount(JobLogTable, { props: { rows, busy: null }, attachTo: document.body, global: { plugins: [router] } })
    const providers = w.findAll('[data-testid=job-provider]').map((x) => x.text())
    expect(providers).toEqual(['Calendar', 'Google Calendar', 'Webhook', 'Email to the host', 'Google Meet'])
    expect(w.findAll('[data-testid=job-event]').map((x) => x.text())).toContain('Booking created')
    const text = w.text()
    expect(text).not.toMatch(/Email Queue|mail, created|webhook, created|Status 200/)
    expect(text).toContain('Host has no calendar connected')
    expect(text).toContain('Answered 200')
    expect(text).toContain('Meet link ready')
    expect(w.findAll('th').map((x) => x.text())).not.toContain('Action')
    await w.setProps({ rows: [...rows, row({ status: 'Failed', reason: 'The email server refused it.' })] })
    expect(w.findAll('th').map((x) => x.text())).toContain('Action')
    expect(w.find('[data-testid=job-retry]').exists()).toBe(true)
    w.unmount()
  })
  it('the card badge sits in the header row beside the name', () => {
    const w = mount(IntegrationCard, { props: { card: card({ parts: ['calendar', 'meet', 'mail'] }), isAdmin: false } })
    const h3 = w.get('h3')
    expect(h3.element.parentElement?.parentElement?.contains(w.get('[data-testid=card-badge]').element)).toBe(true)
    w.unmount()
  })
})
