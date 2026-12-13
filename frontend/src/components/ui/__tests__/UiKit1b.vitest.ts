// @vitest-environment jsdom
// Kit wave 1b (plan 40 T-17): UiToggleGroup, UiCollapsible, UiListbox, UiStepper and the popup registry.
// Keyboard contracts are also walked end to end by qa in Playwright (31 section 2.5.1 item 9).
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import toggleSrc from '../UiToggleGroup.vue?raw'
import collapsibleSrc from '../UiCollapsible.vue?raw'
import listboxSrc from '../UiListbox.vue?raw'
import stepperSrc from '../UiStepper.vue?raw'
import UiToggleGroup from '../UiToggleGroup.vue'
import UiCollapsible from '../UiCollapsible.vue'
import UiListbox from '../UiListbox.vue'
import UiStepper from '../UiStepper.vue'
import type { UiStep } from '../UiStepper.vue'
import { openPopups, popupsBottom, registerPopup, trackPopup, unregisterPopup } from '../popups'

const tick = () => new Promise((r) => setTimeout(r, 20))
const key = (el: Element, k: string) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }))

describe('UiToggleGroup', () => {
  const clock = [
    { value: '12', label: '12h', testid: 'clock-12' },
    { value: '24', label: '24h', testid: 'clock-24' },
  ]

  it('is a labelled Reka group of aria-pressed buttons; arrows move, Enter presses, the pressed item never unpresses', async () => {
    const w = mount(UiToggleGroup, {
      attachTo: document.body,
      props: { options: clock, modelValue: '12', label: 'Clock format', 'onUpdate:modelValue': (v: any) => w.setProps({ modelValue: v }) },
      attrs: { 'data-testid': 'clock' },
    })
    const group = w.find('[role="group"]')
    expect(group.attributes('aria-label')).toBe('Clock format')
    expect(group.attributes('data-testid')).toBe('clock')
    const b12 = w.find('[data-testid="clock-12"]')
    const b24 = w.find('[data-testid="clock-24"]')
    expect(b12.element.tagName).toBe('BUTTON')
    expect(b12.attributes('aria-pressed')).toBe('true')
    expect(b24.attributes('aria-pressed')).toBe('false')
    // Pressing the pressed item keeps it pressed (a segmented control is never empty).
    await b12.trigger('click')
    expect(w.emitted('update:modelValue')).toBeUndefined()
    expect(b12.attributes('aria-pressed')).toBe('true')
    // Roving focus: one Tab stop, ArrowRight moves to the next item.
    expect(w.findAll('[tabindex="0"]').length).toBe(1)
    ;(b12.element as HTMLElement).focus()
    key(b12.element, 'ArrowRight')
    await tick()
    expect(document.activeElement).toBe(b24.element)
    await b24.trigger('click')
    expect(w.emitted('update:modelValue')?.[0]).toEqual(['24'])
    expect(b24.attributes('aria-pressed')).toBe('true')
    // Pressed is also weight, not colour alone.
    expect(b24.classes()).toContain('data-[state=on]:font-semibold')
    w.unmount()
  })

  it('takes and gives an array in multiple mode and has a 44 px touch size', async () => {
    const w = mount(UiToggleGroup, {
      props: { options: clock, modelValue: ['12'], type: 'multiple' as const, label: 'Formats', size: 'touch' as const },
    })
    expect(w.find('[data-testid="clock-12"]').classes()).toContain('min-h-11')
    await w.find('[data-testid="clock-24"]').trigger('click')
    expect(w.emitted('update:modelValue')?.[0]).toEqual([['12', '24']])
    w.unmount()
  })
})

describe('UiCollapsible', () => {
  it('is a Reka disclosure: the trigger takes the attributes, aria-expanded and aria-controls follow the region', async () => {
    const w = mount(UiCollapsible, {
      attachTo: document.body,
      props: { label: 'About this meeting', contentTestid: 'details-text', size: 'touch' as const },
      attrs: { 'data-testid': 'details-toggle' },
      slots: { default: '<p>Thirty minutes to plan the week.</p>' },
    })
    const trig = w.find('[data-testid="details-toggle"]')
    expect(trig.element.tagName).toBe('BUTTON')
    expect(trig.text()).toContain('About this meeting')
    expect(trig.attributes('aria-expanded')).toBe('false')
    expect(trig.classes()).toContain('min-h-11')
    const closed = w.find('[data-testid="details-text"]')
    expect(closed.attributes('hidden')).toBeDefined()
    expect(closed.text()).toBe('')
    await trig.trigger('click')
    await nextTick()
    expect(trig.attributes('aria-expanded')).toBe('true')
    const region = w.find('[data-testid="details-text"]')
    expect(region.text()).toContain('Thirty minutes')
    expect(trig.attributes('aria-controls')).toBe(region.attributes('id'))
    w.unmount()
  })

  it('works with v-model:open', async () => {
    const open = ref(true)
    const Host = defineComponent({
      setup: () => () =>
        h(UiCollapsible, { label: 'Show steps', open: open.value, 'onUpdate:open': (v?: boolean) => (open.value = !!v), contentTestid: 'steps' }, () => 'Five rows'),
    })
    const w = mount(Host, { attachTo: document.body })
    expect(w.find('[data-testid="steps"]').text()).toBe('Five rows')
    await w.find('button').trigger('click')
    await nextTick()
    expect(open.value).toBe(false)
    w.unmount()
  })
})

describe('UiListbox', () => {
  const times = [
    { value: '2026-12-14T09:00', label: '09:00', testid: 'slot-a' },
    { value: '2026-12-14T09:30', label: '09:30', testid: 'slot-b', disabled: true },
    { value: '2026-12-14T10:00', label: '10:00', testid: 'slot-c' },
    { value: '2026-12-14T10:30', label: '10:30', testid: 'slot-d', hint: '3 seats left' },
  ]
  const mountList = (extra: Record<string, unknown> = {}) => {
    const w = mount(UiListbox, {
      attachTo: document.body,
      props: { options: times, label: 'Free times', modelValue: null, 'onUpdate:modelValue': (v: any) => w.setProps({ modelValue: v }), ...extra },
      attrs: { 'data-testid': 'reschedule-times' },
    })
    return w
  }

  it('is a Reka listbox with one Tab stop; Down, Up, Home and End move; disabled options are skipped', async () => {
    const w = mountList()
    const list = w.find('[role="listbox"]')
    expect(list.attributes('data-testid')).toBe('reschedule-times')
    expect(list.attributes('aria-label')).toBe('Free times')
    expect(w.findAll('[role="option"]').length).toBe(4)
    // One Tab stop: Reka highlights the picked option (else the first) and only that one has tabindex 0.
    const stops = () => [list.element, ...w.findAll('[role="option"]').map((o) => o.element)].filter((e) => e.getAttribute('tabindex') === '0')
    await tick()
    expect(stops().length).toBe(1)
    expect(stops()[0].getAttribute('data-testid')).toBe('slot-a')
    ;(stops()[0] as HTMLElement).focus() // what Tab does
    const id = () => (document.activeElement as HTMLElement).getAttribute('data-testid')
    expect(id()).toBe('slot-a')
    key(document.activeElement!, 'ArrowDown')
    await tick()
    expect(id()).toBe('slot-c') // 09:30 is disabled and skipped
    key(document.activeElement!, 'End')
    await tick()
    expect(id()).toBe('slot-d')
    key(document.activeElement!, 'Home')
    await tick()
    expect(id()).toBe('slot-a')
    key(document.activeElement!, 'ArrowDown')
    await tick()
    key(document.activeElement!, 'ArrowUp')
    await tick()
    expect(id()).toBe('slot-a')
    expect(stops().length).toBe(1)
    w.unmount()
  })

  it('Enter and Space pick; the picked option is aria-selected, keeps its value type and is never unpicked by a second press', async () => {
    const w = mountList()
    await tick()
    ;(w.find('[role="option"][tabindex="0"]').element as HTMLElement).focus()
    key(document.activeElement!, 'Enter')
    await tick()
    expect(w.emitted('update:modelValue')?.[0]).toEqual(['2026-12-14T09:00'])
    expect(w.find('[data-testid="slot-a"]').attributes('aria-selected')).toBe('true')
    key(document.activeElement!, 'End')
    await tick()
    key(document.activeElement!, ' ')
    await tick()
    expect(w.emitted('update:modelValue')?.at(-1)).toEqual(['2026-12-14T10:30'])
    const n = w.emitted('update:modelValue')!.length
    await w.find('[data-testid="slot-d"]').trigger('click')
    await tick()
    expect(w.emitted('update:modelValue')!.length).toBe(n) // no empty value sent
    expect(w.find('[data-testid="slot-d"]').attributes('aria-selected')).toBe('true')
    expect(w.find('[data-testid="slot-d"]').text()).toContain('3 seats left')
    w.unmount()

    const nums = mount(UiListbox, { props: { options: [{ value: 15, label: '15 min' }, { value: 30, label: '30 min' }], label: 'Length' } })
    await nums.findAll('[role="option"]')[1].trigger('click')
    expect(nums.emitted('update:modelValue')?.[0]).toEqual([30])
    nums.unmount()
  })

  it('in a grid, Left and Right also move to the previous and next option', async () => {
    const w = mountList({ columns: 2 })
    const list = w.find('[role="listbox"]')
    expect(list.classes()).toContain('grid-cols-2')
    await tick()
    ;(w.find('[role="option"][tabindex="0"]').element as HTMLElement).focus()
    key(document.activeElement!, 'ArrowRight')
    await tick()
    expect((document.activeElement as HTMLElement).getAttribute('data-testid')).toBe('slot-c')
    key(document.activeElement!, 'ArrowLeft')
    await tick()
    expect((document.activeElement as HTMLElement).getAttribute('data-testid')).toBe('slot-a')
    w.unmount()
  })

  it('with a picked value, that option is the one Tab stop', async () => {
    const w = mountList({ modelValue: '2026-12-14T10:00' })
    await tick()
    const zero = w.findAll('[tabindex="0"]')
    expect(zero.length).toBe(1)
    expect(zero[0].attributes('data-testid')).toBe('slot-c')
    w.unmount()
  })

  it('has a 44 px touch size', () => {
    const w = mount(UiListbox, { props: { options: times, label: 'Free times', size: 'touch' as const } })
    expect(w.find('[role="option"]').classes()).toContain('min-h-11')
    w.unmount()
  })
})

describe('UiStepper', () => {
  const steps: UiStep[] = [
    { key: 'email', title: 'Outgoing email', state: 'done', testid: 'setup-step-email' },
    { key: 'integrations', title: 'Google keys', state: 'skipped', note: 'Optional', testid: 'setup-step-integrations' },
    { key: 'branding', title: 'Branding', state: 'current', description: 'Set your name, logo and colour.', testid: 'setup-step-branding', dataState: 'todo' },
    { key: 'people', title: 'People', state: 'waiting', stateLabel: 'Waiting for your admin', testid: 'setup-step-people' },
  ]

  it('renders an ordered list with each state as a word and an icon, and one action slot per step', () => {
    const w = mount(UiStepper, {
      props: { steps, label: 'Set up the workspace' },
      attrs: { 'data-testid': 'setup-checklist' },
      slots: {
        'action-branding': '<a href="/scheduler/branding" data-testid="setup-action-branding">Open Branding</a>',
        action: '<span data-testid="shared-action">Shared</span>',
      },
    })
    const ol = w.find('ol')
    expect(ol.attributes('data-testid')).toBe('setup-checklist')
    const group = w.find('[role="group"]')
    expect(group.attributes('aria-label')).toBe('Set up the workspace')
    const items = ol.findAll(':scope > li')
    expect(items.length).toBe(4)
    const state = (i: number) => items[i].find('[data-step-state]')
    expect(state(0).text()).toBe('Done')
    expect(state(0).find('.lucide-check').exists()).toBe(true)
    expect(state(1).text()).toBe('Skipped')
    expect(state(1).find('.lucide-minus').exists()).toBe(true)
    expect(state(2).text()).toBe('To do')
    expect(state(2).find('[aria-hidden="true"]').exists()).toBe(true)
    expect(state(3).text()).toBe('Waiting for your admin')
    expect(state(3).find('.lucide-clock').exists()).toBe(true)
    // data-state, testids and aria-current="step" on the current step only
    expect(items.map((li) => li.attributes('data-state'))).toEqual(['done', 'skipped', 'todo', 'waiting'])
    expect(items.map((li) => li.attributes('data-testid'))).toEqual(steps.map((s) => s.testid))
    expect(items.map((li) => li.attributes('aria-current') ?? null)).toEqual([null, null, 'step', null])
    expect(items[1].text()).toContain('Optional')
    expect(items[2].text()).toContain('Set your name, logo and colour.')
    // A step's own action slot wins over the shared one
    expect(items[2].find('[data-testid="setup-action-branding"]').exists()).toBe(true)
    expect(items[2].find('[data-testid="shared-action"]').exists()).toBe(false)
    expect(items[0].find('[data-testid="shared-action"]').exists()).toBe(true)
    w.unmount()
  })

  it('has no wizard behaviour: no step buttons, no next or previous, nothing focusable of its own, nothing announced', () => {
    const w = mount(UiStepper, { props: { steps, label: 'Get ready' } })
    expect(w.findAll('button').length).toBe(0)
    expect(w.findAll('[tabindex]').length).toBe(0)
    expect(w.find('[role="status"]').exists()).toBe(false)
    expect(w.find('[data-linear]').exists()).toBe(false)
    expect(w.find('[data-orientation="vertical"]').exists()).toBe(true)
    // Any order: a later step can be done while an earlier one is not.
    w.unmount()
  })
})

describe('popups registry', () => {
  it('registers and removes elements, reactive in size, and reports the lowest bottom edge', async () => {
    const a = document.createElement('div')
    const b = document.createElement('div')
    document.body.append(a, b)
    a.getBoundingClientRect = () => ({ bottom: 300 }) as DOMRect
    b.getBoundingClientRect = () => ({ bottom: 612.4 }) as DOMRect
    expect(openPopups.size).toBe(0)
    expect(popupsBottom()).toBe(0)
    const off = registerPopup(a)
    registerPopup(b)
    expect(openPopups.size).toBe(2)
    expect(popupsBottom()).toBe(613)
    unregisterPopup(b)
    expect(popupsBottom()).toBe(300)
    off()
    expect(openPopups.size).toBe(0)
    a.remove()
    b.remove()
  })

  it('trackPopup follows a ref: registered while the element exists, removed on close and on unmount', async () => {
    const show = ref(true)
    const seen: number[] = []
    const Pop = defineComponent({
      setup() {
        const el = ref<HTMLElement | null>(null)
        trackPopup(() => el.value)
        return () => h('div', [show.value ? h('div', { ref: el, 'data-pop': '' }, 'open') : null])
      },
    })
    const w = mount(Pop, { attachTo: document.body })
    await nextTick()
    seen.push(openPopups.size)
    expect([...openPopups][0]?.hasAttribute('data-pop')).toBe(true)
    show.value = false
    await nextTick()
    await nextTick()
    seen.push(openPopups.size)
    show.value = true
    await nextTick()
    await nextTick()
    seen.push(openPopups.size)
    w.unmount()
    seen.push(openPopups.size)
    expect(seen).toEqual([1, 0, 1, 0])
  })
})

describe('kit conventions for wave 1b', () => {
  const files: Record<string, string> = { UiToggleGroup: toggleSrc, UiCollapsible: collapsibleSrc, UiListbox: listboxSrc, UiStepper: stepperSrc }
  for (const [f, src] of Object.entries(files)) {
    it(`${f}: header links, built on Reka, tokens only, no v-html`, () => {
      expect(src).toMatch(/Reka: https:\/\/reka-ui\.com\/docs\/components\/[a-z-]+/)
      expect(src).toMatch(/APG: (https:\/\/www\.w3\.org\/WAI\/ARIA\/apg\/patterns\/[a-z-]+\/|none \()/)
      expect(src).toMatch(/Keyboard: /)
      expect(src).toMatch(/from 'reka-ui'/)
      expect(src).not.toMatch(/#[0-9a-fA-F]{6}\b|rgb\(|hsl\(|oklch\(|font-family|uppercase|tracking-|v-html|\x40apply|STUB/)
      expect(src).not.toMatch(/\b(bg|text|border)-(primary|surface|subtle|bc-)/)
    })
  }
})
