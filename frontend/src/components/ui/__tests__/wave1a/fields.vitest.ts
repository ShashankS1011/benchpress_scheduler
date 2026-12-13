// @vitest-environment jsdom
// Kit wave 1a (plan 40 T-15): the field-like wrappers keep their props and data-testid pass-through, tie help and
// error to the control (aria-describedby), give the error line "<testid>-error", and size themselves 44 px on the
// guest shell (UiSelect, UiCombobox) like UiButton.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { boot } from '@/boot'
import { UiCheckbox, UiCombobox, UiRadioGroup, UiSelect, UiSwitch, UiTabs } from '../..'

let w: VueWrapper | undefined
afterEach(() => {
  w?.unmount()
  w = undefined
  document.body.replaceChildren()
  boot.kind = 'host'
})

const describedBy = (el: Element) => (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)

describe('UiSelect', () => {
  it('testid and class on the trigger; label for it; the error line tied and named "<testid>-error"', () => {
    w = mount(UiSelect, {
      attachTo: document.body,
      props: { options: [{ label: '09:00', value: 540 }], modelValue: 540, label: 'From', error: 'Pick a later time' },
      attrs: { 'data-testid': 'range-start', class: 'w-32' },
    })
    const trig = w.get('[data-testid="range-start"]')
    expect(trig.attributes('role')).toBe('combobox')
    expect(trig.classes()).toContain('w-32')
    expect(trig.attributes('data-size')).toBe('md')
    expect(w.get('label').attributes('for')).toBe(trig.attributes('id'))
    const err = w.get('[data-testid="range-start-error"]')
    expect(err.text()).toContain('Error:')
    expect(err.text()).toContain('Pick a later time')
    expect(describedBy(trig.element)).toContain(err.attributes('id'))
    expect(trig.attributes('aria-invalid')).toBe('true')
  })
  it('help is tied when there is no error; size touch is the default on the guest shell', () => {
    boot.kind = 'guest'
    w = mount(UiSelect, { props: { options: [{ label: 'A', value: 'a' }], help: 'Shown to guests' }, attrs: { 'data-testid': 's' } })
    const trig = w.get('[data-testid="s"]')
    expect(trig.attributes('data-size')).toBe('touch')
    expect(trig.classes()).toContain('min-h-11')
    const help = w.get('[data-part="help"]')
    expect(describedBy(trig.element)).toEqual([help.attributes('id')])
  })
})

describe('UiCombobox', () => {
  it('testid on the input; the clear button is a UiButton with a name; error line named "<testid>-error"', async () => {
    w = mount(UiCombobox, {
      attachTo: document.body,
      props: { options: [{ label: 'Europe/Paris', value: 'Europe/Paris' }], modelValue: 'Europe/Paris', clearable: true, label: 'Zone', error: 'Pick a zone' },
      attrs: { 'data-testid': 'zone-search' },
    })
    const input = w.get('[data-testid="zone-search"]')
    expect(input.element.tagName).toBe('INPUT')
    expect(input.attributes('role')).toBe('combobox')
    const clear = w.get('button[aria-label="Clear"]')
    expect(clear.attributes('data-variant')).toBe('quiet')
    await clear.trigger('click')
    expect(w.emitted('update:modelValue')?.[0]).toEqual([null])
    expect(w.get('[data-testid="zone-search-error"]').text()).toContain('Pick a zone')
    expect(describedBy(input.element)).toContain(w.get('[data-testid="zone-search-error"]').attributes('id'))
  })
  it('is 44 px (touch) on the guest shell', () => {
    boot.kind = 'guest'
    w = mount(UiCombobox, { props: { options: [] }, attrs: { 'data-testid': 'c' } })
    expect(w.get('[data-testid="c"]').attributes('data-size')).toBe('touch')
  })
})

describe('UiSwitch', () => {
  it('testid on the switch; label toggles; state shows a check, not colour alone; error tied', async () => {
    w = mount(UiSwitch, {
      attachTo: document.body,
      props: { modelValue: true, label: 'Active', error: 'Turn it on first', 'onUpdate:modelValue': (v: boolean) => w!.setProps({ modelValue: v }) },
      attrs: { 'data-testid': 'f-active' },
    })
    const sw = w.get('[data-testid="f-active"]')
    expect(sw.attributes('role')).toBe('switch')
    expect(sw.attributes('aria-checked')).toBe('true')
    expect(sw.find('.lucide-check').exists()).toBe(true)
    expect(describedBy(sw.element)).toContain(w.get('[data-testid="f-active-error"]').attributes('id'))
    ;(w.get('label').element as HTMLLabelElement).click()
    expect(w.emitted('update:modelValue')?.[0]).toEqual([false])
  })
})

describe('UiCheckbox', () => {
  it('testid on the checkbox; the error line is "<testid>-error" and tied (T-31 request); mixed shows a dash', async () => {
    w = mount(UiCheckbox, {
      attachTo: document.body,
      props: { modelValue: false, label: 'I agree', required: true, error: 'Tick this to book.' },
      attrs: { 'data-testid': 'bf-consent' },
    })
    const box = w.get('[data-testid="bf-consent"]')
    expect(box.attributes('role')).toBe('checkbox')
    const err = w.get('[data-testid="bf-consent-error"]')
    expect(err.text()).toContain('Tick this to book.')
    expect(describedBy(box.element)).toContain(err.attributes('id'))
    expect(w.get('label').text()).toContain('(required)')
    await box.trigger('keydown', { key: 'Enter' })
    expect(w.emitted('update:modelValue')).toBeUndefined()
    await box.trigger('click')
    expect(w.emitted('update:modelValue')?.[0]).toEqual([true])
    await w.setProps({ modelValue: 'indeterminate' })
    expect(box.attributes('aria-checked')).toBe('mixed')
    expect(box.find('.lucide-minus').exists()).toBe(true)
  })
})

describe('UiRadioGroup', () => {
  it('testid on the root; group named by its label; list dots, error tied to the group', () => {
    w = mount(UiRadioGroup, {
      attachTo: document.body,
      props: { modelValue: 'b', label: 'Save new bookings as', error: 'Pick one', options: [{ value: 'a', label: 'Lead' }, { value: 'b', label: 'Contact' }] },
      attrs: { 'data-testid': 'booking-mode' },
    })
    const root = w.get('[data-testid="booking-mode"]')
    const group = root.get('[role="radiogroup"]')
    expect(document.getElementById(group.attributes('aria-labelledby')!)?.textContent).toBe('Save new bookings as')
    expect(group.attributes('aria-describedby')).toBe(w.get('[data-testid="booking-mode-error"]').attributes('id'))
    const radios = w.findAll('[role="radio"]')
    expect(radios.map((r) => r.attributes('aria-checked'))).toEqual(['false', 'true'])
  })
  it('swatches pick a readable check colour from the brand defaults, never a literal', () => {
    w = mount(UiRadioGroup, { props: { modelValue: '#FDE68A', ariaLabel: 'Colour', variant: 'swatches' as const, options: [{ value: '#FDE68A', label: 'Sand' }, { value: '#1E3A8A', label: 'Navy' }] } })
    const chips = w.findAll('[role="radio"] > span')
    // jsdom normalises the inline colour to rgb(); the light chip gets the dark ink, the dark chip the near-white
    expect(chips[0].attributes('style')).toContain('color: rgb(35, 31, 24)')
    expect(chips[1].attributes('style')).toContain('color: rgb(248, 253, 252)')
  })
})

describe('UiTabs', () => {
  it('testid lands on the root; segmented and line variants; counts use tabular figures', () => {
    w = mount(UiTabs, {
      props: { modelValue: 'a', ariaLabel: 'Time format', variant: 'segmented' as const, tabs: [{ value: 'a', label: '12h', count: 3 }, { value: 'b', label: '24h' }] },
      attrs: { 'data-testid': 'f-time-format' },
    })
    const root = w.get('[data-testid="f-time-format"]')
    expect(root.get('[role="tablist"]').attributes('data-variant')).toBe('segmented')
    expect(root.get('[role="tablist"]').attributes('aria-label')).toBe('Time format')
    expect(w.get('.tabular-nums').text()).toBe('3')
  })
})
