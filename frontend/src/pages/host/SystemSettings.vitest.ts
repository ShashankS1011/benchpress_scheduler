// @vitest-environment jsdom
// Settings > System: Frappe's own Scheduler Settings, Website Settings and User records through frappe-ui resources.
// The secret key is never filled in nor sent unless typed; the Website Settings switches show only to someone who may
// change Website Settings; the group is hidden from a Scheduler admin.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
const method = vi.fn()
const list = vi.fn()
const insert = vi.fn()
const getDoc = vi.fn()
const setDoc = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...args: any[]) => get(...args), post: vi.fn() }, ApiError: class {} }))
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => ({ submit: (params: unknown) => method(options.url, params) }),
  createListResource: (options: { doctype: string; filters?: unknown }) => {
    const resource: any = {
      data: null,
      filters: options.filters,
      update: (changes: object) => Object.assign(resource, changes),
      reload: async () => (resource.data = await list(options.doctype, resource.filters)),
      insert: { submit: (values: unknown) => insert(options.doctype, values) },
    }
    return resource
  },
  createDocumentResource: (options: { doctype: string }) => {
    const resource: any = {
      doc: null,
      reload: async () => (resource.doc = await getDoc(options.doctype)),
      setValue: { submit: async (values: unknown) => (resource.doc = await setDoc(options.doctype, values)) },
    }
    return resource
  },
}))
vi.mock('@/stores/session', () => ({ session: { user: 'staff@example.com' } }))
import SystemSettings from './SystemSettings.vue'
import { settingsGroups } from '@/lib/settings'

const SETTINGS = { jitsi_base_url: 'https://meet.jit.si', pending_expiry_hours: 48, turnstile_site_key: '0x4FAKE', turnstile_secret_key: '**********' }
const WEBSITE = { disable_signup: 1, home_page: '' }
const ARJUN = { name: 'arjun@example.com', full_name: 'Arjun Rao', email: 'arjun@example.com', last_login: '2026-12-01 10:00:00' }

function answer({ users = [ARJUN] as any[], website = WEBSITE as any, mayChangeWebsite = true, existing = {} as any } = {}) {
  getDoc.mockImplementation((doctype: string) => Promise.resolve(doctype === 'Website Settings' ? website : SETTINGS))
  list.mockImplementation((doctype: string) => Promise.resolve(doctype === 'User' ? users : []))
  method.mockImplementation((url: string) =>
    Promise.resolve(url === 'frappe.client.has_permission' ? { has_permission: mayChangeWebsite } : url === 'frappe.client.get_value' ? existing : null),
  )
}

async function show() {
  const wrapper = mount(SystemSettings, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return wrapper
}

describe('Settings > System', () => {
  beforeEach(() => {
    for (const mock of [get, method, list, insert, getDoc, setDoc]) mock.mockReset()
  })

  it('shows the saved values, never the secret, and saves the form without the empty secret', async () => {
    answer()
    const wrapper = await show()
    expect(getDoc).toHaveBeenCalledWith('Scheduler Settings')
    expect(wrapper.get('[data-testid=bot-check-state]').text()).toBe('On')
    expect((wrapper.get('[data-testid=f-turnstile-site]').element as HTMLInputElement).value).toBe('0x4FAKE')
    expect((wrapper.get('[data-testid=f-turnstile-secret]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.text()).toContain('A secret key is saved')
    await wrapper.get('[data-testid=f-expiry]').setValue('24')
    setDoc.mockResolvedValueOnce({ ...SETTINGS, pending_expiry_hours: 24 })
    await wrapper.get('[data-testid=system-form]').trigger('submit')
    await flushPromises()
    expect(setDoc).toHaveBeenCalledWith('Scheduler Settings', { jitsi_base_url: 'https://meet.jit.si', pending_expiry_hours: '24', turnstile_site_key: '0x4FAKE' })
    expect(wrapper.get('[data-testid=system-saved]').text()).toBe('Saved')
  })

  it("the controller's field errors land by their fields; Turn off sends both keys empty", async () => {
    answer()
    const wrapper = await show()
    setDoc.mockRejectedValueOnce({ status: 417, data: { fields: { jitsi_base_url: 'Jitsi server must be a web address that starts with https://.' } } })
    await wrapper.get('[data-testid=f-jitsi]').setValue('http://meet.example.com')
    await wrapper.get('[data-testid=system-form]').trigger('submit')
    await flushPromises()
    expect(wrapper.text()).toContain('Jitsi server must be a web address that starts with https://.')
    expect(wrapper.find('[data-testid=system-saved]').exists()).toBe(false)
    setDoc.mockResolvedValueOnce({ ...SETTINGS, turnstile_site_key: '', turnstile_secret_key: null })
    await wrapper.get('[data-testid=bot-check-off]').trigger('click')
    await flushPromises()
    await (wrapper.findComponent({ name: 'UiAlertDialog' }).vm as any).$emit('confirm')
    await flushPromises()
    expect(setDoc).toHaveBeenLastCalledWith('Scheduler Settings', { turnstile_site_key: '', turnstile_secret_key: '' })
    expect(wrapper.get('[data-testid=bot-check-state]').text()).toBe('Off')
  })

  it('lists the admins, invites a new address with a User Invitation and adds an existing account with bulk_add_roles', async () => {
    answer()
    const wrapper = await show()
    expect(wrapper.get('[data-testid=admins-list]').text()).toContain('Arjun Rao')
    get.mockResolvedValueOnce({ email_ready: true })
    const answered = method.getMockImplementation()!
    method.mockImplementation((url: string, params: unknown) =>
      url === 'frappe.core.api.user_invitation.invite_by_email' ? Promise.resolve({ invited_emails: ['nina@example.com'] }) : answered(url, params),
    )
    await wrapper.get('[data-testid=admin-add-email]').setValue('Nina@Example.com')
    await wrapper.get('[data-testid=admin-add-name]').setValue('Nina Park')
    await wrapper.get('[data-testid=admin-add-form]').trigger('submit')
    await flushPromises()
    expect(insert).not.toHaveBeenCalled()
    expect(method).toHaveBeenCalledWith('frappe.core.api.user_invitation.invite_by_email', {
      emails: 'nina@example.com',
      roles: ['Scheduler Admin'],
      redirect_to_path: '/scheduler',
      app_name: 'benchpress_scheduler',
      host_full_name: 'Nina Park',
    })
    expect(wrapper.get('[data-testid=admin-added]').text()).toBe('nina@example.com is invited as a Scheduler Admin. They become one when they accept the email invitation.')
    answer({ existing: { name: 'omar@example.com', enabled: 1 } })
    await wrapper.get('[data-testid=admin-add-email]').setValue('omar@example.com')
    await wrapper.get('[data-testid=admin-add-form]').trigger('submit')
    await flushPromises()
    expect(method).toHaveBeenCalledWith('frappe.core.doctype.user.user.bulk_add_roles', { users: ['omar@example.com'], roles: ['Scheduler Admin'] })
    expect(wrapper.get('[data-testid=admin-added]').text()).toBe('omar@example.com is now a Scheduler Admin.')
  })

  it('invites no one while outgoing email is not set up', async () => {
    answer()
    const wrapper = await show()
    get.mockResolvedValueOnce({ email_ready: false })
    await wrapper.get('[data-testid=admin-add-email]').setValue('nina@example.com')
    await wrapper.get('[data-testid=admin-add-name]').setValue('Nina Park')
    await wrapper.get('[data-testid=admin-add-form]').trigger('submit')
    await flushPromises()
    expect(method).not.toHaveBeenCalledWith('frappe.core.api.user_invitation.invite_by_email', expect.anything())
    expect(wrapper.text()).toContain('Outgoing email is not set up yet, so no invitation can be sent.')
  })

  it('removes the role with bulk_remove_roles', async () => {
    answer()
    const wrapper = await show()
    await wrapper.get('[data-testid="admin-remove-arjun@example.com"]').trigger('click')
    await flushPromises()
    answer({ users: [] })
    await (wrapper.findAllComponents({ name: 'UiAlertDialog' })[1].vm as any).$emit('confirm')
    await flushPromises()
    expect(method).toHaveBeenCalledWith('frappe.core.doctype.user.user.bulk_remove_roles', { users: ['arjun@example.com'], roles: ['Scheduler Admin'] })
    expect(wrapper.find('[data-testid=admins-empty]').exists()).toBe(true)
  })

  it('the System group is for Benchpress staff only', () => {
    const keys = (admin: boolean, staff: boolean) => settingsGroups(admin, staff).flatMap((group) => group.sections.map((section) => section.key))
    expect(keys(true, true)).toContain('system')
    expect(keys(true, false)).not.toContain('system')
    expect(keys(false, false)).not.toContain('system')
    expect(keys(true, false)).toContain('email')
  })
})

describe('Settings > System: sign-in and the site address', () => {
  beforeEach(() => {
    for (const mock of [get, method, list, insert, getDoc, setDoc]) mock.mockReset()
  })

  it('each switch saves only its own Website Settings field and shows the saved state', async () => {
    answer()
    const wrapper = await show()
    expect(wrapper.get('[data-testid=sw-signup]').attributes('aria-checked')).toBe('false')
    expect(wrapper.get('[data-testid=sw-product]').attributes('aria-checked')).toBe('false')
    expect(wrapper.text()).toContain('A new account cannot open Scheduler')
    setDoc.mockResolvedValueOnce({ disable_signup: 0, home_page: '' })
    await wrapper.get('[data-testid=sw-signup]').trigger('click')
    await flushPromises()
    expect(setDoc).toHaveBeenCalledWith('Website Settings', { disable_signup: 0 })
    expect(wrapper.get('[data-testid=sw-signup]').attributes('aria-checked')).toBe('true')
    expect(wrapper.get('[data-testid=switch-saved]').text()).toBe('Saved')
    setDoc.mockResolvedValueOnce({ disable_signup: 0, home_page: 'product' })
    await wrapper.get('[data-testid=sw-product]').trigger('click')
    await flushPromises()
    expect(setDoc).toHaveBeenLastCalledWith('Website Settings', { home_page: 'product' })
    expect(wrapper.get('[data-testid=sw-product]').attributes('aria-checked')).toBe('true')
    expect((wrapper.get('[data-testid=f-turnstile-site]').element as HTMLInputElement).value).toBe('0x4FAKE')
  })

  it('without permission to change Website Settings: no switches and no Website Settings read, only who can', async () => {
    answer({ mayChangeWebsite: false })
    const wrapper = await show()
    expect(method).toHaveBeenCalledWith('frappe.client.has_permission', { doctype: 'Website Settings', docname: 'Website Settings', perm_type: 'write' })
    expect(getDoc).not.toHaveBeenCalledWith('Website Settings')
    expect(wrapper.find('[data-testid=sw-signup]').exists()).toBe(false)
    expect(wrapper.get('[data-testid=access-who]').text()).toContain('Website Manager role')
  })
})
