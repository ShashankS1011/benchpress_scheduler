// @vitest-environment jsdom
// Settings › Sign-in (design.md Option C): Frappe's own records through frappe-ui resources, a fake server behind
// them. The lock-out guard on the screen (refusal under the row with its way out, the race after a re-read, the
// server's refusal, the confirm before password goes off), New accounts, the key dialog (Frappe's fixed addresses,
// Keycloak's label, the Calendars and apps keys, a secret never sent empty) and the Custom provider page (its callback
// address filled in from the label). Only Benchpress staff see the section.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

const call = vi.fn()
const list = vi.fn()
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => ({ submit: (params: any) => call(options.url, params) }),
  createListResource: (options: { doctype: string }) => {
    const resource: any = { data: null, reload: async () => (resource.data = await list(options.doctype)) }
    return resource
  },
}))
vi.mock('@/components/host/eventtype/clipboard', () => ({ copyText: vi.fn(async () => true), absoluteUrl: (path: string) => path }))
import SignInSettings from './SignInSettings.vue'
import ProviderDialog from '@/components/host/signin/ProviderDialog.vue'
import { records } from '@/components/host/signin/records'
import type { LoginKey } from '@/components/host/signin/guard'
import type { ProviderKind } from '@/components/host/signin/providers'
import { settingsGroups } from '@/lib/settings'

interface Server {
  system: { disable_user_pass_login: number; login_with_email_link: number }
  ldap: number
  google: string
  signup: number
  mayChangeWebsite: boolean
  keys: Record<string, any>[]
  /** What the next re-read answers instead (another window changed it). */
  later?: Partial<Server>
  refuse?: string
}
let server: Server
const GOOGLE = { name: 'google', social_login_provider: 'Google', provider_name: 'Google', enable_social_login: 1, client_id: 'g-id', base_url: 'https://www.googleapis.com', client_secret: '*****', redirect_url: '/api/method/frappe.integrations.oauth2_logins.login_via_google' }

function fail(exc_type: string) {
  return Object.assign(new Error('refused'), { exc_type, status: 417, messages: ['Refused'] })
}

function backend() {
  let reads = 0
  list.mockImplementation(async () => {
    reads += 1
    if (reads > 1 && server.later) Object.assign(server, server.later, { later: undefined })
    return server.keys.map((key) => ({ ...key }))
  })
  call.mockImplementation(async (url: string, params: any) => {
    if (url === 'frappe.client.get_value' && params.doctype === 'System Settings') return { ...server.system }
    if (url === 'frappe.client.get_value' && params.doctype === 'Social Login Key') return server.keys.find((key) => key.name === params.filters.name)
    if (url === 'frappe.client.get_single_value') {
      return { 'LDAP Settings': server.ldap, 'Google Settings': server.google, 'Website Settings': server.signup }[params.doctype as string]
    }
    if (url === 'frappe.client.has_permission') return { has_permission: server.mayChangeWebsite }
    if (url === 'frappe.client.get_password') return 'calendar-secret'
    if (url === '/api/method/run_doc_method') {
      const kind = params.args.provider
      const message =
        kind === 'Keycloak'
          ? { provider_name: 'Keycloak', enable_social_login: 1, custom_base_url: 1, authorize_url: '/protocol/openid-connect/auth', access_token_url: '/protocol/openid-connect/token', redirect_url: '/api/method/frappe.integrations.oauth2_logins.login_via_keycloak' }
          : { ...GOOGLE, client_id: undefined, client_secret: undefined, enable_social_login: 1 }
      // as api.ts hands it over: run_doc_method's body also carries the unsaved record in `docs`
      return { docs: [{ doctype: 'Social Login Key', __islocal: 1 }], message }
    }
    if (server.refuse) throw fail(server.refuse)
    if (url === 'frappe.client.set_value' && params.doctype === 'System Settings') return Object.assign(server.system, params.fieldname)
    if (url === 'frappe.client.set_value' && params.doctype === 'Website Settings') {
      server.signup = params.fieldname.disable_signup
      return { disable_signup: server.signup }
    }
    if (url === 'frappe.client.set_value' && params.doctype === 'Social Login Key') {
      const key = server.keys.find((row) => row.name === params.name)!
      Object.assign(key, params.fieldname)
      return { ...key }
    }
    if (url === 'frappe.client.insert') {
      const doc = { ...params.doc, name: params.doc.provider_name.replace(/[ -]/g, '_').toLowerCase(), client_secret: '*****' }
      server.keys.push(doc)
      return doc
    }
    if (url === 'frappe.client.delete') {
      server.keys = server.keys.filter((key) => key.name !== params.name)
      return null
    }
    return null
  })
}

const tid = (id: string) => document.body.querySelector<HTMLElement>(`[data-testid="${id}"]`)
const sets = () => call.mock.calls.filter(([url]) => ['frappe.client.set_value', 'frappe.client.insert', 'frappe.client.delete'].includes(url))
let wrapper: VueWrapper | undefined
let router: Router

async function show(query: Record<string, string> = {}) {
  backend()
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  await router.push({ path: '/', query: { settings: 'sign-in', ...query } })
  await router.isReady()
  wrapper = mount(SignInSettings, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  return wrapper
}
async function click(id: string) {
  tid(id)!.click()
  await flushPromises()
}

beforeEach(() => {
  call.mockReset()
  list.mockReset()
  server = { system: { disable_user_pass_login: 0, login_with_email_link: 0 }, ldap: 0, google: '', signup: 1, mayChangeWebsite: true, keys: [] }
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  document.body.replaceChildren()
})

describe('Settings › Sign-in: ways in and the guard', () => {
  it('says what a visitor sees and marks the only way in before anyone clicks', async () => {
    await show()
    expect(tid('sign-in-sentence')?.textContent).toBe('The sign-in page shows email and password. New people cannot create an account: they join by invite.')
    expect(tid('way-only-password')?.textContent).toBe('Only way in')
    expect(tid('way-switch-password')?.getAttribute('aria-checked')).toBe('true')
  })

  it('refuses turning off the last way: nothing is sent, the reason shows under the row with a way out', async () => {
    await show()
    await click('way-switch-password')
    expect(sets()).toHaveLength(0)
    expect(tid('way-refusal')?.getAttribute('role')).toBe('alert')
    expect(tid('way-refusal')?.textContent).toContain('Password sign-in is the only way in now. Turn on another way first')
    expect(tid('way-switch-password')?.getAttribute('aria-checked')).toBe('true')
    expect(document.activeElement).toBe(tid('way-switch-password'))
    await click('way-out')
    expect(sets()).toEqual([['frappe.client.set_value', { doctype: 'System Settings', name: 'System Settings', fieldname: { login_with_email_link: 1 } }]])
    expect(tid('way-refusal')).toBeNull()
    expect(tid('way-only-password')).toBeNull()
  })

  it('reads the records again before a save that lowers the count: another window may have turned the last other way off', async () => {
    server.keys = [{ ...GOOGLE }]
    server.later = { keys: [{ ...GOOGLE, enable_social_login: 0 }] }
    await show()
    await click('way-switch-password')
    expect(sets()).toHaveLength(0)
    expect(tid('way-refusal')?.textContent).toContain('Not saved. The sign-in settings changed in another window, so Password sign-in is the only way in now.')
  })

  it('asks before password goes off while Google stays, then saves', async () => {
    server.keys = [{ ...GOOGLE }]
    await show()
    await click('way-switch-password')
    expect(tid('password-off-dialog')?.textContent).toContain('People then sign in with Google only, site administrators included.')
    expect(sets()).toHaveLength(0)
    await click('password-off-confirm')
    expect(sets()).toEqual([['frappe.client.set_value', { doctype: 'System Settings', name: 'System Settings', fieldname: { disable_user_pass_login: 1 } }]])
    expect(tid('way-only-provider:google')?.textContent).toBe('Only way in')
  })

  it("the server's refusal (another path got there first) shows the same words under the row", async () => {
    server.keys = [{ ...GOOGLE }]
    server.system.login_with_email_link = 1
    await show()
    server.refuse = 'LastWayInError'
    await click('way-switch-provider:google')
    expect(tid('way-refusal')?.textContent).toContain('Not saved.')
  })

  it('New accounts saves Website Settings, and shows only to someone who may change it', async () => {
    await show()
    await click('sw-signup')
    expect(sets()).toEqual([['frappe.client.set_value', { doctype: 'Website Settings', name: 'Website Settings', fieldname: { disable_signup: 0 } }]])
    expect(tid('sign-in-sentence')?.textContent).toContain('New people can create an account.')
    wrapper?.unmount()
    document.body.replaceChildren()
    server.mayChangeWebsite = false
    call.mockClear()
    await show()
    expect(tid('sw-signup')).toBeNull()
    expect(tid('signup-who')?.textContent).toContain('Website Manager role')
    // a System Manager without Website Manager may not even read Website Settings: nothing is asked, nothing is said
    expect(call.mock.calls.some(([url, params]) => url === 'frappe.client.get_single_value' && params.doctype === 'Website Settings')).toBe(false)
    expect(tid('sign-in-sentence')?.textContent).toBe('The sign-in page shows email and password.')
  })

  it('Google keys in Calendars and apps: the ready row opens the key dialog with those keys picked', async () => {
    server.google = 'g-id'
    await show()
    await click('way-switch-ready:google')
    expect(tid('provider-dialog')).not.toBeNull()
    expect(tid('pd-client-id')).toBeNull()
    expect((tid('pd-redirect') as HTMLInputElement).value).toBe(window.location.origin + '/api/method/frappe.integrations.oauth2_logins.login_via_google')
  })
})

describe('the key dialog of a named provider', () => {
  async function dialog(props: { kind: ProviderKind; editing?: LoginKey }) {
    backend()
    records.keys.splice(0)
    wrapper = mount(ProviderDialog, { attachTo: document.body, props: { open: true, ...props } })
    await flushPromises()
    return wrapper
  }
  async function type(id: string, value: string) {
    const input = tid(id) as HTMLInputElement
    input.value = value
    input.dispatchEvent(new Event('input'))
    await flushPromises()
  }

  it("Keycloak: inserted with Frappe's fixed addresses and record name, then the button label set", async () => {
    await dialog({ kind: 'Keycloak' })
    await type('pd-label', 'Company account')
    await type('pd-base-url', 'https://sso.example.com/realms/acme/')
    await type('pd-client-id', 'bp-scheduler')
    await type('pd-client-secret', 's3cret')
    await click('pd-save')
    const [insert, relabel] = sets()
    expect(insert[0]).toBe('frappe.client.insert')
    expect(insert[1].doc).toMatchObject({
      doctype: 'Social Login Key',
      social_login_provider: 'Keycloak',
      provider_name: 'Keycloak',
      enable_social_login: 1,
      base_url: 'https://sso.example.com/realms/acme',
      client_id: 'bp-scheduler',
      client_secret: 's3cret',
      authorize_url: '/protocol/openid-connect/auth',
      sign_ups: '',
    })
    expect(relabel).toEqual(['frappe.client.set_value', { doctype: 'Social Login Key', name: 'keycloak', fieldname: { provider_name: 'Company account' } }])
  })

  it('Google with the Calendars and apps keys: the secret is read on save, copied in and never shown', async () => {
    records.googleClientId = 'g-id'
    await dialog({ kind: 'Google' })
    expect(document.body.textContent).not.toContain('calendar-secret')
    await click('pd-save')
    expect(call).toHaveBeenCalledWith('frappe.client.get_password', { doctype: 'Google Settings', name: 'Google Settings', fieldname: 'client_secret' })
    expect(sets()[0][1].doc).toMatchObject({ client_id: 'g-id', client_secret: 'calendar-secret', provider_name: 'Google' })
    expect(document.body.textContent).not.toContain('calendar-secret')
    records.googleClientId = ''
  })

  it('edit: a secret is sent only when typed (an empty one would remove it)', async () => {
    server.keys = [{ ...GOOGLE, client_id: 'other-id' }]
    await dialog({ kind: 'Google', editing: { ...GOOGLE, client_id: 'other-id' } })
    expect(tid('pd-client-secret')?.closest('[data-ui]')?.textContent || document.body.textContent).toContain('A secret is saved')
    await type('pd-client-id', 'new-id')
    await click('pd-save')
    const [update] = sets()
    expect(update[1].fieldname).toEqual({ client_id: 'new-id', sign_ups: '' })
  })
})

describe('the Custom provider page', () => {
  it('fills in the callback address from the name on the button and saves the addresses as paths', async () => {
    await show({ way: 'new', type: 'custom' })
    expect(tid('custom-provider-page')).not.toBeNull()
    const set = async (id: string, value: string) => {
      const input = tid(id) as HTMLInputElement
      input.value = value
      input.dispatchEvent(new Event('input'))
      await flushPromises()
    }
    await set('cp-label', 'Company SSO')
    expect((tid('cp-redirect') as HTMLInputElement).value).toBe(window.location.origin + '/api/method/frappe.integrations.oauth2_logins.custom/company_sso')
    await set('cp-client-id', 'bp')
    await set('cp-client-secret', 'secret')
    await set('cp-base-url', 'https://sso.example.com')
    await set('cp-authorize', '/oauth/authorize')
    await set('cp-token', '/oauth/token')
    await set('cp-userinfo', '/userinfo')
    await click('cp-more')
    await set('cp-auth-data', '["not an object"]')
    await click('cp-save')
    expect(sets()).toHaveLength(0)
    expect(document.body.textContent).toContain('Enter a JSON object')
    await set('cp-auth-data', '{"scope": "openid email"}')
    await click('cp-save')
    expect(sets()[0][1].doc).toMatchObject({
      social_login_provider: 'Custom',
      provider_name: 'Company SSO',
      redirect_url: '/api/method/frappe.integrations.oauth2_logins.custom/company_sso',
      custom_base_url: 1,
      base_url: 'https://sso.example.com',
      api_endpoint: '/userinfo',
      auth_url_data: '{"scope": "openid email"}',
      enable_social_login: 1,
    })
    expect(router.currentRoute.value.query.way).toBeUndefined()
  })

  it('refuses a name that would take a named provider’s record', async () => {
    await show({ way: 'new', type: 'custom' })
    const input = tid('cp-label') as HTMLInputElement
    input.value = 'Google'
    input.dispatchEvent(new Event('input'))
    await flushPromises()
    await click('cp-save')
    expect(document.body.textContent).toContain('A provider with this name is already added')
    expect(sets()).toHaveLength(0)
  })
})

describe('who sees the sign-in sections', () => {
  it('Benchpress staff only: a Scheduler admin and a host never get them', () => {
    const keys = (admin: boolean, staff: boolean) => settingsGroups(admin, staff).flatMap((group) => group.sections.map((section) => section.key))
    expect(keys(true, true)).toEqual(expect.arrayContaining(['system', 'sign-in', 'oauth-apps']))
    for (const [admin, staff] of [
      [true, false],
      [false, false],
    ] as const) {
      expect(keys(admin, staff)).not.toContain('sign-in')
      expect(keys(admin, staff)).not.toContain('oauth-apps')
    }
  })
})
