// @vitest-environment jsdom
// Settings > Email: Benchpress staff read and save Frappe's own Email Account through frappe-ui resources; a Scheduler
// admin sees the state from admin.get_health and the setup checklist. The password is never filled in from the
// server and is sent only when typed.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
/** frappe.client calls the screen makes, by url; list reads by doctype. */
const method = vi.fn()
const list = vi.fn()
const insert = vi.fn()
const setValue = vi.fn()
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
      setValue: { submit: (values: unknown) => setValue(options.doctype, values) },
    }
    return resource
  },
}))
const staff = vi.hoisted(() => ({ on: true }))
const session = vi.hoisted(() => ({ user: 'staff@example.com' }))
vi.mock('@/stores/session', () => ({ session, isSystemManager: () => staff.on }))
vi.mock('@/stores/branding', () => ({ brand: { organisation_name: 'Example Co' } }))
import EmailSettings from './EmailSettings.vue'

const HEALTH = { email_ready: true, mail_waiting: 0, mail_failed_7d: 0 }
const ROW = {
  name: 'Example Bookings',
  email_id: 'bookings@example.com',
  auth_method: 'Basic',
  connected_app: null,
  smtp_server: 'smtp.office365.com',
  smtp_port: '587',
  use_tls: 1,
  use_ssl_for_outgoing: 0,
  login_id: null,
  login_id_is_different: 0,
  no_smtp_authentication: 0,
  password: '****************',
}

function answer(rows: unknown[], health = HEALTH, queue: unknown[] = []) {
  get.mockImplementation((name: string) => Promise.resolve(name === 'admin.get_health' ? health : { workspace: { steps: [] } }))
  list.mockImplementation((doctype: string) => Promise.resolve(doctype === 'Email Account' ? rows : queue))
  method.mockImplementation((url: string) => Promise.resolve(url === 'frappe.client.get_count' ? 0 : { name: 'COMM-1' }))
}

async function show() {
  const wrapper = mount(EmailSettings, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })
  await flushPromises()
  return wrapper
}

describe('Settings > Email', () => {
  beforeEach(() => {
    for (const mock of [get, method, list, insert, setValue]) mock.mockReset()
    staff.on = true
  })

  it('not set up, staff: Google is picked and fills the server; a new account is inserted with the typed password', async () => {
    answer([], { email_ready: false, mail_waiting: 3, mail_failed_7d: 0 })
    const wrapper = await show()
    expect(list).toHaveBeenCalledWith('Email Account', { enable_outgoing: 1, default_outgoing: 1 })
    expect(wrapper.get('[data-testid=email-status]').attributes('data-ready')).toBe('0')
    expect(wrapper.get('[data-testid=email-waiting]').text()).toContain('3 emails are waiting')
    expect((wrapper.get('[data-testid=email-server]').element as HTMLInputElement).value).toBe('smtp.gmail.com')
    expect(wrapper.get('[data-testid=email-provider-help]').html()).toContain('https://support.google.com/accounts/answer/185833')
    expect(wrapper.find('[data-testid=email-test]').exists()).toBe(false)
    await wrapper.get('[data-testid=email-address]').setValue('Bookings@Example.com')
    await wrapper.get('[data-testid=email-sender]').setValue('Example Bookings')
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    expect(insert).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Enter the password')
    await wrapper.get('[data-testid=email-password]').setValue('app-password')
    insert.mockResolvedValueOnce({ name: 'Example Bookings' })
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    expect(method).toHaveBeenCalledWith('frappe.client.get_count', { doctype: 'Email Account', filters: { email_id: 'bookings@example.com' } })
    expect(insert).toHaveBeenCalledWith(
      'Email Account',
      expect.objectContaining({
        email_account_name: 'Example Bookings',
        email_id: 'bookings@example.com',
        smtp_server: 'smtp.gmail.com',
        smtp_port: '587',
        use_tls: 1,
        default_outgoing: 1,
        track_email_status: 0,
        password: 'app-password',
      }),
    )
  })

  it("ready: the masked password is never filled in or sent, and Frappe's refusal lands on its field", async () => {
    answer([ROW])
    const wrapper = await show()
    expect(wrapper.get('[data-testid=email-status]').text()).toContain('Mail goes out from Example Bookings <bookings@example.com>')
    expect((wrapper.get('[data-testid=email-password]').element as HTMLInputElement).value).toBe('')
    expect(wrapper.text()).toContain('A password is saved')
    setValue.mockRejectedValueOnce({ status: 417, exc_type: 'ValidationError', messages: ['Invalid Outgoing Mail Server or Port: [Errno 111] Connection refused'] })
    await wrapper.get('[data-testid=email-port]').setValue('1026')
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    const [doctype, values] = setValue.mock.calls[0]
    expect([doctype, values.name, values.smtp_port]).toEqual(['Email Account', 'Example Bookings', '1026'])
    expect(values).not.toHaveProperty('password')
    expect(wrapper.text()).toContain('Could not reach the mail server')
    expect(wrapper.find('[data-testid=email-saved]').exists()).toBe(false)
  })

  it('a new sender name is renamed first, then the rest saved under the new name', async () => {
    answer([ROW])
    const wrapper = await show()
    await wrapper.get('[data-testid=email-sender]').setValue('Acme Scheduling')
    setValue.mockResolvedValueOnce({})
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    expect(method).toHaveBeenCalledWith('frappe.client.rename_doc', { doctype: 'Email Account', old_name: 'Example Bookings', new_name: 'Acme Scheduling' })
    expect(setValue.mock.calls[0][1].name).toBe('Acme Scheduling')
    expect(wrapper.get('[data-testid=email-saved]').text()).toContain('accepted the sign-in')
  })

  it('a taken name stops at the rename with nothing saved; a refusal after the rename says what is saved', async () => {
    answer([ROW])
    const wrapper = await show()
    await wrapper.get('[data-testid=email-sender]').setValue('Taken Name')
    method.mockRejectedValueOnce({ status: 409, exc_type: 'DuplicateEntryError', messages: ['Another Email Account with name Taken Name exists, select another name'] })
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    expect(setValue).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('Another email account already uses this sender name')
    expect(wrapper.find('[data-testid=email-error]').exists()).toBe(false)
    await wrapper.get('[data-testid=email-sender]').setValue('Acme Scheduling')
    await wrapper.get('[data-testid=email-port]').setValue('1026')
    setValue.mockRejectedValueOnce({ status: 417, exc_type: 'ValidationError', messages: ['Invalid Outgoing Mail Server or Port: refused'] })
    await wrapper.get('[data-testid=email-form]').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid=email-error]').text()).toContain('The new sender name, Acme Scheduling, is saved. Nothing else is saved yet.')
    expect(wrapper.text()).toContain('Could not reach the mail server')
  })

  it("the test email is Frappe's make, sent now; the queue row says whether the server took it", async () => {
    answer([ROW], HEALTH, [{ status: 'Sent', error: null }])
    const wrapper = await show()
    await wrapper.get('[data-testid=email-test] form').trigger('submit')
    await flushPromises()
    expect(method).toHaveBeenCalledWith(
      'frappe.core.doctype.communication.email.make',
      expect.objectContaining({ recipients: 'staff@example.com', subject: 'Test email from Example Co', send_email: 1, now: 1, sender: 'Example Bookings <bookings@example.com>' }),
    )
    expect(list).toHaveBeenLastCalledWith('Email Queue', { communication: 'COMM-1' })
    expect(wrapper.get('[data-testid=email-test-result]').text()).toContain('Sent to staff@example.com')
    answer([ROW], HEALTH, [{ status: 'Not Sent', error: 'Traceback\nfrappe.email.smtp.InvalidEmailCredentials: Please check your email login credentials.' }])
    await wrapper.get('[data-testid=email-test] form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid=email-test-result]').text()).toContain('refused the user name or password')
  })

  it('a Scheduler admin: no Email Account call, no form and no test, only the state and what to ask for', async () => {
    staff.on = false
    answer([], { email_ready: false, mail_waiting: 0, mail_failed_7d: 0 })
    const wrapper = await show()
    expect(list).not.toHaveBeenCalled()
    expect(get).toHaveBeenCalledWith('host.get_setup_state')
    expect(wrapper.find('[data-testid=email-form]').exists()).toBe(false)
    expect(wrapper.find('[data-testid=email-test]').exists()).toBe(false)
    expect(wrapper.get('[data-testid=email-ask]').text()).toContain('Your site administrator sets up the sending account')
  })

  it('a Scheduler admin with email working sees the account name from the setup checklist', async () => {
    staff.on = false
    get.mockImplementation((name: string) =>
      Promise.resolve(name === 'admin.get_health' ? HEALTH : { workspace: { steps: [{ key: 'email', detail: { account: 'Example Bookings' } }] } }),
    )
    const wrapper = await show()
    expect(wrapper.get('[data-testid=email-status]').attributes('data-ready')).toBe('1')
    expect(wrapper.get('[data-testid=email-status]').text()).toContain('Mail goes out from Example Bookings.')
    expect(wrapper.find('[data-testid=email-form]').exists()).toBe(false)
  })
})
