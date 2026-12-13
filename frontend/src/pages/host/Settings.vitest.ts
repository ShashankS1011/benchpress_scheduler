// @vitest-environment jsdom
// Settings for an admin without a host profile: their own account (name, photo, time zone; owner, 12 Dec 2026) and a
// short line about taking bookings with Make me a host (never for the built-in Administrator).
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
const post = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) }, ApiError: class {} }))
// frappe.client through frappe-ui: reads go to `get`, writes to `post`, with the method's dotted name
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => ({
    fetch: (params: unknown) => get(options.url, params),
    submit: (params: unknown) => post(options.url, params),
  }),
}))
const session = vi.hoisted(() => ({ user: 'Administrator', fullName: 'Administrator', host: null as any, isAdmin: true }))
vi.mock('@/stores/session', () => ({ session, isAdmin: () => session.isAdmin }))
import Settings from './Settings.vue'

async function show() {
  const w = mount(Settings, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return w
}

describe('Settings without a host profile', () => {
  beforeEach(() => {
    get.mockReset()
    post.mockReset()
    Object.assign(session, { user: 'Administrator', fullName: 'Administrator', host: null, isAdmin: true })
  })

  it('Administrator: their own account form, a line with Open People, no Make me a host, no host profile call', async () => {
    const account = { email: 'admin@example.com', first_name: 'Administrator', last_name: '', full_name: 'Administrator', user_image: '', time_zone: 'Asia/Kolkata' }
    get.mockImplementation((url: string) => Promise.resolve(url === 'frappe.client.get_value' ? account : {}))
    post.mockResolvedValue({ ...account, first_name: 'Site', last_name: 'Admin', full_name: 'Site Admin' })
    const w = await show()
    expect(w.find('[data-testid=account-form]').exists()).toBe(true)
    expect(w.get('[data-testid=account-email]').text()).toBe('admin@example.com')
    expect(w.get('[data-testid=settings-no-host]').text()).toContain('You do not take bookings with this account')
    expect(w.find('[data-testid=settings-no-host-people]').exists()).toBe(true)
    expect(w.find('[data-testid=make-me-host]').exists()).toBe(false)
    expect(get).toHaveBeenCalledWith('frappe.client.get_value', { doctype: 'User', filters: { name: 'Administrator' }, fieldname: ['email', 'full_name', 'first_name', 'last_name', 'user_image', 'time_zone'] })
    expect(get.mock.calls.some(([, params]) => (params as any)?.doctype === 'Scheduler Host')).toBe(false)
    await w.get('form[data-testid=account-form], [data-testid=account-form] form').trigger('submit')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('frappe.client.set_value', {
      doctype: 'User',
      name: 'Administrator',
      fieldname: { first_name: 'Administrator', last_name: '', user_image: '', time_zone: 'Asia/Kolkata' },
    })
    expect(session.fullName).toBe('Site Admin')
  })

  it('a workspace admin can make themselves a host', async () => {
    Object.assign(session, { user: 'owner@example.com', fullName: 'Owner' })
    get.mockResolvedValue({ email: 'owner@example.com', first_name: 'Owner', last_name: '', full_name: 'Owner', user_image: '', time_zone: 'UTC' })
    post.mockResolvedValue({})
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload })
    const w = await show()
    await w.get('[data-testid=make-me-host] button, button[data-testid=make-me-host]').trigger('click')
    await flushPromises()
    expect(post).toHaveBeenCalledWith('admin.make_me_host', {})
    expect(reload).toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('a host gets the profile form as before', async () => {
    Object.assign(session, { user: 'host@example.com', host: { name: 'HOST-1', slug: 'h' }, isAdmin: false })
    get.mockImplementation((url: string) =>
      Promise.resolve(
        url === 'frappe.client.get_value' ? { name: 'HOST-1', display_name: 'Host', slug: 'host-one', timezone: 'UTC', time_format: '24 h' } : { cards: [], mail: null },
      ),
    )
    post.mockImplementation((_url: string, params: any) => Promise.resolve({ ...params.fieldname, time_format: '24 h' }))
    const w = await show()
    expect(w.find('[data-testid=settings-no-host]').exists()).toBe(false)
    expect(get).toHaveBeenCalledWith('frappe.client.get_value', {
      doctype: 'Scheduler Host',
      filters: { name: 'HOST-1' },  // by name from the boot data: a host may not filter hosts by `user`
      fieldname: ['name', 'display_name', 'slug', 'photo', 'bio', 'timezone', 'time_format'],
    })
    // the profile is saved on the host's own row, never who they are or whether they take bookings
    await w.vm.$nextTick()
    await (w.vm as any).$.setupState.save()
    await flushPromises()
    const [url, params] = post.mock.calls[0]
    expect(url).toBe('frappe.client.set_value')
    expect(params.doctype).toBe('Scheduler Host')
    expect(params.name).toBe('HOST-1')
    expect(Object.keys(params.fieldname).sort()).toEqual(['bio', 'display_name', 'photo', 'slug', 'time_format', 'timezone'])
  })
})
