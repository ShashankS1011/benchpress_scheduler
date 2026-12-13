// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import BrandForm, { isHex, typedHex, SWATCHES } from '../BrandForm.vue'
import swatchData from '../../../../../benchpress_scheduler/design/swatches.json'
import brandDefaults from '../../../../../benchpress_scheduler/design/brand-defaults.json'
import { brandVars, contrast, brandTokens } from '@/design/brand.js'

const data = () => ({ organisation_name: 'Demo Co', short_name: '', logo: '', logo_dark: '', favicon: '', primary_color: '#4361EE', accent_color: '#805DCA', email_footer_text: '' })

describe('colour input', () => {
  it('validates #RRGGBB only', () => {
    expect(isHex('#0F766E')).toBe(true)
    expect(isHex('#0f766e')).toBe(true)
    for (const bad of ['0F766E', '#0F76', '#GGGGGG', '#0F766E1', 'red', '']) expect(isHex(bad)).toBe(false)
  })
  it('typedHex keeps hash and digits', () => {
    expect(typedHex('0f76')).toBe('#0f76')
    expect(typedHex('#zz12ab99')).toBe('#12ab99')
  })
  it('uses swatches and a text field, never a native colour input', () => {
    const w = mount(BrandForm, { props: { modelValue: data() }, attachTo: document.body })
    expect(w.find('input[type=color]').exists()).toBe(false)
    // T-45: one colour field (the stored accent drives no token, 44-ux-spec 6.12), so one row of swatches
    expect(w.findAll('[role=radio]').length).toBe(SWATCHES.length)
    w.unmount()
  })
  it('shows an error for an invalid hex and emits the typed value', async () => {
    const w = mount(BrandForm, { props: { modelValue: { ...data(), primary_color: '#12' } }, attachTo: document.body })
    expect(w.get('[data-testid=colour-primary_color]').text()).toContain('#RRGGBB')
    await w.get('[data-testid=hex-primary_color]').setValue('0f766e')
    const ev = w.emitted('update:modelValue')!
    expect((ev[ev.length - 1][0] as any).primary_color).toBe('#0F766E')
    w.unmount()
  })
  it('clicking a swatch sets the colour', async () => {
    const w = mount(BrandForm, { props: { modelValue: data() }, attachTo: document.body })
    const radios = w.get('[data-testid=colour-primary_color]').findAll('[role=radio]')
    await radios[2].trigger('click')
    const ev = w.emitted('update:modelValue')!
    expect((ev[ev.length - 1][0] as any).primary_color).toBe(SWATCHES[2])
    w.unmount()
  })
})

// T-45 (ux): Branding on the kit, the live preview on brandVars, the saved state on the page.

// Scheduler Branding is read and saved through frappe-ui's document resource (frappe.client)
const docMock = vi.hoisted(() => ({ get: vi.fn(), set: vi.fn() }))
vi.mock('@/api', () => ({ api: { get: vi.fn(), post: vi.fn() }, ApiError: class ApiError extends Error { data: any; constructor(m: string, d?: any) { super(m); this.data = d } } }))
vi.mock('frappe-ui', () => ({
  createDocumentResource: () => {
    const resource: any = {
      doc: null,
      reload: async () => (resource.doc = await docMock.get()),
      setValue: { submit: async (values: unknown) => (resource.doc = await docMock.set(values)) },
    }
    return resource
  },
}))
vi.mock('@/stores/branding', () => ({ updateBranding: vi.fn() }))

describe('BrandForm on the kit (T-45)', () => {
  it('swatches come from swatches.json in order, the teal radio is named by its hex', () => {
    expect(SWATCHES).toEqual(swatchData.branding.map((s) => s.value))
    const w = mount(BrandForm, { props: { modelValue: data() }, attachTo: document.body })
    const names = w.get('[data-testid=colour-primary_color]').findAll('[role=radio]').map((r) => r.attributes('aria-label'))
    expect(names).toContain('#0F766E')
    expect(w.find('[data-testid=hex-accent_color]').exists()).toBe(false)
    w.unmount()
  })
  it('the format message and the placeholder take the default colour from brand-defaults.json', async () => {
    const w = mount(BrandForm, { props: { modelValue: { ...data(), primary_color: '#12' } }, attachTo: document.body })
    expect(w.get('[data-testid=colour-primary_color]').text()).toContain(brandDefaults.primary_color)
    expect(w.get('[data-testid=hex-primary_color]').attributes('placeholder')).toBe(brandDefaults.primary_color)
    w.unmount()
  })
  it('keeps every test id; a new image says "Not saved yet" and has no toast', () => {
    const w = mount(BrandForm, { props: { modelValue: { ...data(), logo: '/files/new.png' }, saved: { logo: '' } }, attachTo: document.body })
    for (const id of ['brand-form', 'f-org-name', 'f-short-name', 'f-footer', 'slot-logo', 'slot-logo_dark', 'slot-favicon', 'choose-logo', 'file-logo', 'remove-logo', 'img-logo', 'colour-primary_color', 'hex-primary_color'])
      expect(w.find(`[data-testid="${id}"]`).exists(), id).toBe(true)
    expect(w.get('[data-testid=pending-logo]').text()).toBe('Not saved yet. Save to keep it.')
    expect(document.querySelector('[data-toast-status]')).toBeNull()
    w.unmount()
  })
  it('no raw button, input type=color or native select in the form', () => {
    const w = mount(BrandForm, { props: { modelValue: data() }, attachTo: document.body })
    expect(w.find('select').exists()).toBe(false)
    expect(w.find('input[type=color]').exists()).toBe(false)
    w.unmount()
  })
  it('each logo sits on its own plate in either app mode (CEO-R M12): logo light, dark logo dark', () => {
    document.documentElement.classList.add('dark')
    const w = mount(BrandForm, { props: { modelValue: { ...data(), logo: '/files/l.png', logo_dark: '/files/d.png' } }, attachTo: document.body })
    const plate = (k: string) => w.get(`[data-testid="img-${k}"]`).element.parentElement as HTMLElement
    expect(plate('logo').dataset.plate).toBe('light')
    expect(plate('logo').style.colorScheme).toBe('light')
    expect(plate('logo').classList.contains('dark')).toBe(false)
    expect(plate('logo_dark').dataset.plate).toBe('dark')
    expect(plate('logo_dark').classList.contains('dark')).toBe(true)
    w.unmount()
    document.documentElement.classList.remove('dark')
  })
})

describe('Branding page (T-45)', () => {
  const record = { organisation_name: 'Demo Co', short_name: '', logo: '', logo_dark: '', favicon: '', primary_color: '#4361EE', accent_color: '#3D9C94', email_footer_text: '' }
  async function page() {
    docMock.get.mockResolvedValue({ ...record })
    docMock.set.mockImplementation(async (values: any) => ({ ...record, ...values }))
    const Branding = (await import('@/pages/host/Branding.vue')).default
    const w = mount(Branding, { attachTo: document.body, global: { stubs: { RouterLink: true } } })
    await flushPromises()
    return w
  }
  const previewVar = (w: any, n: string) => (w.get('[data-testid=brand-preview]').element as HTMLElement).style.getPropertyValue(n)

  it('says under the title that the admin sets this up for the whole workspace', async () => {
    const w = await page()
    expect(w.text()).toContain('You set this up for the whole workspace. Booking pages, emails and this app show it.')
    w.unmount()
  })
  it('the preview is brandVars(primary, mode) and follows name, colour and mode', async () => {
    const w = await page()
    expect(previewVar(w, '--color-accent')).toBe(brandVars('#4361EE', 'light')['--color-accent'])
    await w.get('[data-testid=f-org-name]').setValue('Acme Studio')
    expect(w.get('[data-testid=preview-name]').text()).toBe('Acme Studio')
    await w.get('[data-testid=hex-primary_color]').setValue('#F59E0B')
    for (const [k, v] of Object.entries(brandVars('#F59E0B', 'light'))) expect(previewVar(w, k), k).toBe(v)
    await w.get('[data-testid=preview-mode]').findAll('button').find((b) => b.text() === 'Dark')!.trigger('click')
    expect(w.get('[data-testid=brand-preview]').attributes('data-mode')).toBe('dark')
    expect(w.get('[data-testid=brand-preview]').classes()).toContain('dark')
    for (const [k, v] of Object.entries(brandVars('#F59E0B', 'dark'))) expect(previewVar(w, k), k).toBe(v)
    w.unmount()
  })
  it('#F59E0B is corrected to readable text in both modes, as in the app', () => {
    for (const m of ['light', 'dark'] as const) {
      const t = brandTokens('#F59E0B', m)
      expect(contrast(t['--color-accent'], t['--color-accent-ink'])).toBeGreaterThanOrEqual(4.5)
    }
  })
  it('a save shows "Branding saved" beside Save, no toast, then "Unsaved changes" after an edit; accent is not sent', async () => {
    const w = await page()
    await w.get('[data-testid=f-org-name]').setValue('Demo Co Consulting')
    expect(w.get('[data-testid=branding-status]').text()).toBe('Unsaved changes')
    await w.get('[data-testid=branding-form]').trigger('submit')
    await flushPromises()
    expect(docMock.set).toHaveBeenCalledTimes(1)
    const sent = docMock.set.mock.calls[0][0]
    expect(sent.organisation_name).toBe('Demo Co Consulting')
    expect('accent_color' in sent).toBe(false)
    expect('logo' in sent).toBe(false)
    expect(w.get('[data-testid=branding-saved]').text()).toBe('Branding saved')
    expect(document.querySelector('[data-toast-status]')).toBeNull()
    await w.get('[data-testid=f-short-name]').setValue('Demo')
    expect(w.find('[data-testid=branding-saved]').exists()).toBe(false)
    expect(w.get('[data-testid=branding-status]').text()).toBe('Unsaved changes')
    w.unmount()
  })
  it('an empty name or a bad colour blocks the save, with the message by the field', async () => {
    docMock.set.mockClear()
    const w = await page()
    await w.get('[data-testid=f-org-name]').setValue('  ')
    await w.get('[data-testid=hex-primary_color]').setValue('red')
    await w.get('[data-testid=branding-form]').trigger('submit')
    await flushPromises()
    expect(docMock.set).not.toHaveBeenCalled()
    expect(w.text()).toContain('Enter the organisation name.')
    expect(w.get('[data-testid=colour-primary_color]').text()).toContain('#RRGGBB')
    expect((w.get('[data-testid=f-org-name]').element as HTMLInputElement).value).toBe('  ')
    w.unmount()
  })
})
