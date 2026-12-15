// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import UiCalendar from './UiCalendar.vue'
import calendarSrc from './UiCalendar.vue?raw'

const tick = () => new Promise((r) => setTimeout(r, 0))

afterEach(() => {
  vi.useRealTimers()
})

describe('UiCalendar', () => {
  it('labels days, disables unavailable ones, honours min/max and emits month change', async () => {
    // A fixed "today" before the month shown: on a real 15 December 2026 the label gained ", today" and this failed.
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-20T12:00:00Z'))
    const w = mount(UiCalendar, {
      attachTo: document.body,
      props: {
        month: '2026-12',
        locale: 'en-GB',
        timeZone: 'UTC',
        weekStartsOn: 1,
        minValue: '2026-12-03',
        maxValue: '2027-01-20',
        isDateUnavailable: (iso: string) => iso === '2026-12-10',
        size: 'lg',
      },
    })
    const day = (iso: string) => w.find(`[data-value="${iso}"]`)
    expect(day('2026-12-15').attributes('aria-label')).toBe('Tuesday, 15 December 2026')
    expect(day('2026-12-10').attributes('aria-label')).toContain('no times')
    expect(day('2026-12-10').attributes('aria-disabled')).toBe('true')
    expect(day('2026-12-01').attributes('aria-disabled')).toBe('true') // before minValue
    expect(day('2026-12-15').attributes('aria-disabled')).toBeUndefined()
    expect(day('2026-12-15').classes()).toContain('h-11')
    expect(day('2026-12-15').classes()).toContain('min-w-11')
    // The initial is shown, the full weekday name is read.
    expect(w.findAll('th')[0].find('[aria-hidden="true"]').text().toLowerCase()).toBe('m')
    expect(w.findAll('th')[0].find('.sr-only').text()).toBe('Monday')
    await w.find('[aria-label="Next month"]').trigger('click')
    expect(w.emitted('update:month')?.[0]).toEqual(['2027-01'])
    w.unmount()
  })

  it('emits the picked day and respects availableDays', async () => {
    const w = mount(UiCalendar, { attachTo: document.body, props: { month: '2026-12', timeZone: 'UTC', locale: 'en-GB', availableDays: ['2026-12-14'] } })
    await w.find('[data-value="2026-12-15"]').trigger('click')
    expect(w.emitted('update:modelValue')).toBeUndefined()
    await w.find('[data-value="2026-12-14"]').trigger('click')
    expect(w.emitted('update:modelValue')?.[0]).toEqual(['2026-12-14'])
    w.unmount()
  })

  it('announces the month in a polite live line only when it changes', async () => {
    const w = mount(UiCalendar, { attachTo: document.body, props: { month: '2026-12', timeZone: 'UTC', locale: 'en-GB' } })
    const live = () => w.find('[data-testid="calendar-month-live"]')
    expect(live().attributes('aria-live')).toBe('polite')
    expect(live().text()).toBe('') // nothing is read on load
    await w.find('[aria-label="Next month"]').trigger('click')
    await tick()
    expect(live().text()).toBe('January 2027')
    await w.find('[aria-label="Previous month"]').trigger('click')
    await tick()
    expect(live().text()).toBe('December 2026')
    // A month set by the caller is announced too.
    await w.setProps({ month: '2027-03' })
    await tick()
    expect(live().text()).toBe('March 2027')
    w.unmount()
  })

  it('gives every day that cannot be picked a text reason, and marks available days and today in words', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-12-11T12:00:00Z'))
    const w = mount(UiCalendar, {
      attachTo: document.body,
      props: {
        month: '2026-12',
        timeZone: 'UTC',
        locale: 'en-GB',
        minValue: '2026-12-04',
        availableDays: ['2026-12-11', '2026-12-14', '2026-12-16'],
        dayReason: (iso: string) => (iso === '2026-12-16' ? undefined : iso === '2026-12-17' ? 'fully booked' : undefined),
        isDateUnavailable: (iso: string) => iso === '2026-12-16',
      },
    })
    const label = (iso: string) => w.find(`[data-value="${iso}"]`).attributes('aria-label')
    expect(label('2026-12-14')).toBe('Monday, 14 December 2026, available')
    expect(label('2026-12-11')).toBe('Friday, 11 December 2026, today, available')
    expect(label('2026-12-15')).toBe('Tuesday, 15 December 2026, no times')
    expect(label('2026-12-17')).toBe('Thursday, 17 December 2026, fully booked')
    expect(label('2026-12-16')).toBe('Wednesday, 16 December 2026, no times')
    expect(label('2026-12-02')).toBe('Wednesday, 2 December 2026, not open for booking')
    // Today is underlined (not colour alone); the number sits in a span inside the cell.
    expect(w.find('[data-value="2026-12-11"] span').classes()).toContain('underline')
    // A day that can be picked is bold and boxed, one that cannot is plain: weight, not colour alone.
    expect(w.find('[data-value="2026-12-14"]').classes()).toContain('font-semibold')
    expect(w.find('[data-value="2026-12-15"]').classes()).toContain('font-normal')
    w.unmount()
  })

  it('gives 44 px day cells and month buttons with size="touch", 36 px with size md plus 44 px under a coarse pointer', () => {
    const t = mount(UiCalendar, { props: { month: '2026-12', timeZone: 'UTC', locale: 'en-GB', size: 'touch' as const } })
    const cell = t.find('[data-value="2026-12-15"]').classes()
    expect(cell).toContain('h-11')
    expect(cell).toContain('min-w-11')
    expect(t.find('[aria-label="Next month"]').classes()).toContain('size-11')
    t.unmount()
    const m = mount(UiCalendar, { props: { month: '2026-12', timeZone: 'UTC', locale: 'en-GB', size: 'md' as const } })
    const c2 = m.find('[data-value="2026-12-15"]').classes()
    expect(c2).toContain('h-9')
    expect(c2).toContain('[@media(pointer:coarse)]:h-11')
    expect(c2).toContain('[@media(pointer:coarse)]:min-w-11')
    m.unmount()
  })

  it('never deselects the picked day, passes data-testid to the root and names the grid with the month', async () => {
    const w = mount(UiCalendar, {
      attachTo: document.body,
      props: { month: '2026-12', modelValue: '2026-12-14', timeZone: 'UTC', locale: 'en-GB', ariaLabel: 'Choose a date' },
      attrs: { 'data-testid': 'slot-calendar' },
    })
    const root = w.find('[data-testid="slot-calendar"]')
    expect(root.exists()).toBe(true)
    expect(root.attributes('aria-label')).toBe('Choose a date, December 2026')
    await w.find('[data-value="2026-12-14"]').trigger('click')
    // The same day again, never an empty value: the day stays picked.
    expect(w.emitted('update:modelValue') ?? []).not.toContainEqual([null])
    expect((w.emitted('update:modelValue') ?? []).every(([v]) => v === '2026-12-14')).toBe(true)
    expect(w.find('[data-value="2026-12-14"]').attributes('data-selected')).toBe('true')
    w.unmount()
  })

  it('follows the kit conventions: header links, tokens only, no hard-coded words', () => {
    const src = calendarSrc
    expect(src).toContain('Reka: https://reka-ui.com/docs/components/calendar')
    expect(src).toMatch(/APG: https:\/\/www\.w3\.org\/WAI\/ARIA\/apg\/patterns\//)
    expect(src).toMatch(/Keyboard: /)
    expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(|oklch\(|font-family|uppercase|tracking-|v-html|\x40apply/)
    expect(src).not.toMatch(/\b(bg|text|border)-(primary|surface|subtle|bc-)/)
  })
})
