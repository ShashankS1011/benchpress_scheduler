// @vitest-environment jsdom
// lib/templates.ts and the link-address rule (30 G9): a template's colours come from design/swatches.json by key, and
// the editor sends `slug` only when the host edited the link field, so the server picks a free one for a repeated
// title instead of answering "You already have an event type with this slug."
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { reactive } from 'vue'

const get = vi.fn()
const post = vi.fn()
const method = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: (...a: any[]) => post(...a) }, ApiError: class extends Error {} }))
vi.mock('frappe-ui', () => ({
  createResource: (options: { url: string }) => {
    const call = (params: unknown) => method(options.url, params)
    return { fetch: call, submit: call }
  },
}))
vi.mock('@/lib/myHost', () => ({ getMyHost: () => Promise.resolve('H-ONE') }))
vi.mock('@/lib/toast', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))
vi.mock('@/stores/session', () => ({ session: { isAdmin: false, host: { slug: 'one', timezone: 'UTC' } } }))
const route = reactive<{ params: Record<string, string>; query: Record<string, string>; fullPath: string }>({ params: {}, query: {}, fullPath: '/event-types/new' })
const replace = vi.fn(async () => {})
vi.mock('vue-router', async (orig) => ({
  ...((await orig()) as object),
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn(), replace }),
  onBeforeRouteLeave: vi.fn(),
}))

import swatches from '../../../benchpress_scheduler/design/swatches.json'
import templatesSource from './templates.ts?raw'
import { TEMPLATE_COLOR_KEYS, eventTemplates, findTemplate, templateColor } from './templates'
import { blankForm, fromServer, sendsSlug, SWATCHES, swatch, toPayload, validate } from '@/components/host/eventtype/model'
import EventTypeEditor from '@/pages/host/EventTypeEditor.vue'

const eventColours = swatches.event_type.map((s) => s.value.toUpperCase())

describe('templates take their colours from swatches.json', () => {
  it('no colour literal is left in lib/templates.ts', () => {
    const src = templatesSource
    expect(src.match(/#[0-9a-fA-F]{3,8}\b/g)).toBeNull()
    expect(src).not.toMatch(/rgba?\(|hsla?\(|oklch\(/)
  })
  it('every key used exists in event_type, and every template colour is a swatch', () => {
    const keys = swatches.event_type.map((s) => s.key)
    for (const k of TEMPLATE_COLOR_KEYS) expect(keys).toContain(k)
    expect(templateColor('teal')).toBe(swatches.event_type.find((s) => s.key === 'teal')!.value.toUpperCase())
    for (const t of eventTemplates()) expect(eventColours).toContain(t.form.color)
  })
  it('the editor swatches and the blank colour come from the same file', () => {
    expect(SWATCHES.map((s) => s.value)).toEqual(eventColours)
    expect(blankForm().color).toBe(swatch('indigo'))
  })
})

describe('link address: sent only when the host edited it', () => {
  it('a template fills a link address but does not send it', () => {
    for (const t of eventTemplates()) {
      expect(t.form.slug_auto).toBe(true)
      expect(t.form.slug).not.toBe('')
      const p = toPayload(t.form)
      expect('slug' in p).toBe(false)
      expect(p.title).toBe(t.form.title)
      expect(validate(t.form).slug).toBeUndefined()
    }
  })
  it('a derived link address is not checked, even when the title gives none', () => {
    const f = { ...findTemplate('intro-call')!.form, title: '!!', slug: '' }
    expect(validate(f).slug).toBeUndefined()
    expect('slug' in toPayload(f)).toBe(false)
  })
  it('once the host edits the link field it is sent and checked', () => {
    const f = { ...findTemplate('intro-call')!.form, slug_auto: false, slug: 'my-intro' }
    expect(sendsSlug(f)).toBe(true)
    expect(toPayload(f).slug).toBe('my-intro')
    expect(validate({ ...f, slug: 'A' }).slug).toBeTruthy()
  })
  it('a saved event type always sends its link address', () => {
    const f = fromServer({ name: 'ET-1', title: 'Intro call', slug: 'intro-call' })
    expect(f.slug_auto).toBe(false)
    expect(toPayload(f).slug).toBe('intro-call')
    expect(toPayload({ ...f, slug_auto: true }).slug).toBe('intro-call')
  })
})

describe('the editor on the template path', () => {
  const saved = { name: 'ET-9', title: 'Intro call', slug: 'intro-call-2', route_key: 'h/one/intro-call-2', url: '/book/h/one/intro-call-2', kind: 'One-on-one' }
  const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null

  beforeEach(() => {
    route.params = {}
    route.query = { template: 'intro-call' }
    get.mockReset().mockImplementation((url: string) =>
      Promise.resolve(url === 'host.get_event_defaults' ? { min_notice_minutes: 60, window_days: 30 } : url === 'host.get_event_type' ? saved : []),
    )
    post.mockReset()
    method.mockReset().mockImplementation((url: string) => Promise.resolve(url === 'frappe.client.insert' ? { name: saved.name } : []))
    replace.mockClear()
  })
  afterEach(() => document.body.replaceChildren())

  async function editor() {
    const w = mount(EventTypeEditor, { attachTo: document.body, global: { stubs: { RouterLink: true } } })
    await flushPromises()
    return w
  }

  it('Create without touching the link field sends no slug; the server picks intro-call-2', async () => {
    await editor()
    const slugInput = q('[data-testid=f-slug] input') || (q('input[data-testid=f-slug]') as HTMLElement)
    expect((slugInput as HTMLInputElement).value).toBe('intro-call')
    q('[data-testid=save]')!.click()
    await flushPromises()
    const inserts = method.mock.calls.filter(([url]) => url === 'frappe.client.insert')
    expect(inserts).toHaveLength(1)
    const { doc } = inserts[0][1]
    expect(doc).toMatchObject({ doctype: 'Scheduler Event Type', owner_kind: 'Host', host: 'H-ONE', title: 'Intro call' })
    expect('slug' in doc).toBe(false)
    expect(get).toHaveBeenCalledWith('host.get_event_type', { name: 'ET-9' })
    expect(replace).toHaveBeenCalled()
    expect(q('[data-testid=slug-prefix]')?.textContent).toContain('intro-call-2')
  })

  it('Create after the host typed a link address sends it', async () => {
    await editor()
    const slugInput = (q('[data-testid=f-slug] input') || q('input[data-testid=f-slug]')) as HTMLInputElement
    slugInput.value = 'my-intro'
    slugInput.dispatchEvent(new Event('input'))
    await flushPromises()
    q('[data-testid=save]')!.click()
    await flushPromises()
    const inserts = method.mock.calls.filter(([url]) => url === 'frappe.client.insert')
    expect(inserts).toHaveLength(1)
    expect(inserts[0][1].doc.slug).toBe('my-intro')
  })
})
