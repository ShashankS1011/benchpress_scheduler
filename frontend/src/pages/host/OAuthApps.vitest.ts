// @vitest-environment jsdom
// Settings › Sign-in for other apps (design.md §5.5): OAuth Client and OAuth Settings through frappe-ui resources.
// Empty is the normal state; an app that registered itself carries a badge; "Let apps register themselves" saves
// OAuth Settings; Add an app inserts with Scheduler hosts and admins allowed and a 32-character secret made in the
// browser, shown once; the client secret is never read back.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

const call = vi.fn()
const list = vi.fn()
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => ({ submit: (params: any) => call(options.url, params) }),
  createListResource: (options: { doctype: string; fields: string[] }) => {
    const resource: any = { data: null, reload: async () => (resource.data = await list(options.doctype, options.fields)) }
    return resource
  },
}))
vi.mock('@/components/host/eventtype/clipboard', () => ({ copyText: vi.fn(async () => true), absoluteUrl: (path: string) => path }))
import OAuthApps from './OAuthApps.vue'

let apps: Record<string, any>[]
let selfRegistration: number
const tid = (id: string) => document.body.querySelector<HTMLElement>(`[data-testid="${id}"]`)
let wrapper: VueWrapper | undefined
let router: Router

function backend() {
  list.mockImplementation(async () => apps.map((app) => ({ ...app })))
  call.mockImplementation(async (url: string, params: any) => {
    if (url === 'frappe.client.get_single_value') return selfRegistration
    if (url === 'frappe.client.set_value' && params.doctype === 'OAuth Settings') return params.fieldname
    if (url === 'frappe.client.insert') return { ...params.doc, name: 'c1e5a90d2', client_id: 'c1e5a90d2' }
    if (url === 'frappe.client.get_value') return { name: 'c1e5a90d2', app_name: 'Intranet wiki', redirect_uris: 'https://wiki.example.com/cb', default_redirect_uri: 'https://wiki.example.com/cb', scopes: 'openid email profile', grant_type: 'Authorization Code', response_type: 'Code', skip_authorization: 0 }
    if (url === 'frappe.client.get_list') return [{ role: 'Scheduler Host' }, { role: 'Scheduler Admin' }, { role: 'System Manager' }]
    if (url === 'frappe.client.set_value') return { name: params.name }
    return null
  })
}
async function show(query: Record<string, string> = {}) {
  backend()
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { template: '<div />' } }] })
  await router.push({ path: '/', query: { settings: 'oauth-apps', ...query } })
  await router.isReady()
  wrapper = mount(OAuthApps, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
}
async function type(id: string, value: string) {
  const input = tid(id) as HTMLInputElement
  input.value = value
  input.dispatchEvent(new Event('input'))
  await flushPromises()
}

beforeEach(() => {
  call.mockReset()
  list.mockReset()
  apps = []
  selfRegistration = 0
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  document.body.replaceChildren()
})

describe('Settings › Sign-in for other apps', () => {
  it('is empty by default, with one action, the switch and the developer addresses', async () => {
    await show()
    expect(tid('oauth-empty')?.textContent).toContain('No app signs in here yet')
    expect(tid('oauth-empty-add')).not.toBeNull()
    expect(tid('sw-self-registration')?.getAttribute('aria-checked')).toBe('false')
    expect(list).toHaveBeenCalledWith('OAuth Client', ['name', 'app_name', 'default_redirect_uri', 'owner'])
  })

  it('lists apps; one that registered itself says so; the switch saves OAuth Settings', async () => {
    apps = [
      { name: 'c1e5a90d2', app_name: 'Intranet wiki', default_redirect_uri: 'https://wiki.example.com/cb', owner: 'staff@example.com' },
      { name: 'zz9', app_name: 'Some agent', default_redirect_uri: 'https://agent.example.com/cb', owner: 'Guest' },
    ]
    await show()
    expect(tid('oauth-row-c1e5a90d2')?.textContent).not.toContain('Registered itself')
    expect(tid('oauth-row-zz9')?.textContent).toContain('Registered itself')
    expect(tid('oauth-row-c1e5a90d2')?.textContent).toContain('wiki.example.com/cb')
    tid('sw-self-registration')!.click()
    await flushPromises()
    expect(call).toHaveBeenCalledWith('frappe.client.set_value', { doctype: 'OAuth Settings', name: 'OAuth Settings', fieldname: { enable_dynamic_client_registration: 1 } })
  })

  it('Add an app: Scheduler hosts and admins may sign in, the browser makes the secret and shows it once', async () => {
    await show({ app: 'new' })
    await type('oa-name', 'Intranet wiki')
    await type('oa-uris', 'https://wiki.example.com/cb\nftp://bad')
    tid('oa-save')!.click()
    await flushPromises()
    expect(document.body.textContent).toContain('Each address starts with https://')
    await type('oa-uris', 'https://wiki.example.com/cb')
    tid('oa-save')!.click()
    await flushPromises()
    const insert = call.mock.calls.find(([url]) => url === 'frappe.client.insert')![1].doc
    expect(insert).toMatchObject({
      doctype: 'OAuth Client',
      app_name: 'Intranet wiki',
      redirect_uris: 'https://wiki.example.com/cb',
      default_redirect_uri: 'https://wiki.example.com/cb',
      scopes: 'openid email profile',
      grant_type: 'Authorization Code',
      response_type: 'Code',
      skip_authorization: 0,
      allowed_roles: [{ role: 'Scheduler Host' }, { role: 'Scheduler Admin' }, { role: 'System Manager' }],
    })
    expect(insert.client_secret).toMatch(/^[A-Za-z2-9]{32}$/)
    expect((tid('oauth-secret-value') as HTMLInputElement).value).toBe(insert.client_secret)
    tid('oauth-secret-done')!.click()
    await flushPromises()
    expect(router.currentRoute.value.query.app).toBe('c1e5a90d2')
  })

  it("an app's page never asks for the client secret", async () => {
    await show({ app: 'c1e5a90d2' })
    expect((tid('oa-client-id') as HTMLInputElement).value).toBe('c1e5a90d2')
    const values = call.mock.calls.find(([url]) => url === 'frappe.client.get_value')![1]
    expect(values.fieldname).not.toContain('client_secret')
    expect(tid('oa-who')?.querySelector('[data-state="checked"]')).not.toBeNull()
  })
})
