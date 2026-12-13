// @vitest-environment jsdom
// R-08: turning off an event type with bookings to come asks first and says those bookings stay.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const get = vi.fn()
const post = vi.fn()
const method = vi.fn()
const copy = vi.fn()
const success = vi.fn()
vi.mock('@/api', () => ({
  api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) },
  getDocumentCopy: (...a: any[]) => copy(...a),
  ApiError: class extends Error {},
}))
vi.mock('frappe-ui', () => ({ createResource: (options: { url: string }) => ({ submit: (params: unknown) => method(options.url, params) }) }))
vi.mock('@/lib/toast', () => ({ toast: { success: (...a: any[]) => success(...a), error: vi.fn(), info: vi.fn() } }))
vi.mock('@/stores/session', () => ({ session: { isAdmin: false } }))
vi.mock('vue-router', async (orig) => ({ ...((await orig()) as object), useRouter: () => ({ push: vi.fn() }) }))
import EventTypes from './EventTypes.vue'

const et = (over: Record<string, unknown>) => ({ name: 'ET1', title: 'Intro call', slug: 'intro', route_key: 'h/one/intro', url: '/book/h/one/intro', kind: 'One-on-one', duration_minutes: 30, color: '#4361ee', is_active: 1, owner_label: '', upcoming: 0, ...over })
const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null

async function page(rows: any[]) {
  get.mockImplementation((url: string) => Promise.resolve(url === 'host.list_event_types' ? rows : []))
  const w = mount(EventTypes, { attachTo: document.body, global: { stubs: { RouterLink: true } } })
  await flushPromises()
  return w
}

describe('Event types on and off', () => {
  beforeEach(() => {
    get.mockReset()
    success.mockReset()
    post.mockReset()
    method.mockReset().mockResolvedValue({})
    copy.mockReset()
  })
  afterEach(() => document.body.replaceChildren())

  it('asks before turning off a type with an upcoming booking', async () => {
    await page([et({ upcoming: 1 })])
    q('[data-testid=active-ET1]')!.click()
    await flushPromises()
    expect(method).not.toHaveBeenCalled()
    expect(q('[data-testid=turn-off-upcoming]')?.textContent).toContain('Its 1 upcoming booking stays: the invitee can still reschedule or cancel it.')
    q('[data-testid=turn-off-confirm]')!.click()
    await flushPromises()
    expect(method).toHaveBeenCalledWith('frappe.client.set_value', { doctype: 'Scheduler Event Type', name: 'ET1', fieldname: 'is_active', value: 0 })
    expect(success.mock.calls[0][0]).toBe('Intro call is off. Its link shows "Page not found". Its 1 upcoming booking stays: the invitee can still reschedule or cancel it.')
  })

  it('turns off at once when nothing is booked', async () => {
    await page([et({})])
    q('[data-testid=active-ET1]')!.click()
    await flushPromises()
    expect(q('[data-testid=turn-off-dialog]')).toBeNull()
    expect(success.mock.calls[0][0]).toBe('Intro call is off. Its link shows "Page not found".')
  })

  it('duplicates through a copy of the document, off and with a fresh link', async () => {
    copy.mockResolvedValue({ name: null, title: 'Intro call', slug: 'intro', route_key: 'h/one/intro', is_active: 1, is_demo: 1, duration_minutes: 30, questions: [{ key: 'topic' }] })
    method.mockResolvedValue({ name: 'ET2', title: 'Intro call (copy)' })
    const w = await page([et({})])
    await (w.vm as any).$.setupState.duplicate(et({}))
    await flushPromises()
    expect(copy).toHaveBeenCalledWith('Scheduler Event Type', 'ET1')
    const [url, params] = method.mock.calls[0]
    expect(url).toBe('frappe.client.insert')
    expect(params.doc).toMatchObject({ doctype: 'Scheduler Event Type', title: 'Intro call (copy)', slug: '', is_active: 0, is_demo: 0, duration_minutes: 30 })
    expect(params.doc).not.toHaveProperty('route_key')
    expect(params.doc).not.toHaveProperty('name')
    expect(success.mock.calls[0][0]).toBe('Intro call (copy) is created. It is off until you switch it on.')
  })
})
