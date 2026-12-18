// @vitest-environment jsdom
// The "Powered by" credit follows the Scheduler Settings show_powered_by switch from the boot object:
// on by default (missing or true), hidden only on an explicit false.
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'

const bootMock = vi.hoisted(() => ({ show_powered_by: undefined as boolean | undefined }))
vi.mock('@/boot', () => ({ boot: bootMock }))

import ProductCredit from '../ProductCredit.vue'

describe('ProductCredit', () => {
  it('shows by default when show_powered_by is missing', () => {
    bootMock.show_powered_by = undefined
    const w = mount(ProductCredit)
    expect(w.text()).toContain('Powered by Benchpress Scheduler')
    expect(w.get('[data-testid=powered-by-link]').attributes('href')).toBe('https://benchpress.cloud')
  })

  it('shows when show_powered_by is true', () => {
    bootMock.show_powered_by = true
    const w = mount(ProductCredit)
    expect(w.find('[data-testid=powered-by]').exists()).toBe(true)
    expect(w.text()).toContain('Powered by Benchpress Scheduler')
  })

  it('renders its own wrapper and takes the caller classes, so hiding leaves no empty line', () => {
    bootMock.show_powered_by = true
    const w = mount(ProductCredit, { attrs: { class: 'mt-3 px-1' } })
    expect(w.element.tagName).toBe('P')
    expect(w.classes()).toContain('mt-3')
    bootMock.show_powered_by = false
    const hidden = mount(ProductCredit, { attrs: { class: 'mt-3 px-1' } })
    expect(hidden.find('p').exists()).toBe(false)
    expect(hidden.html()).not.toContain('mt-3')
  })

  it('is hidden when show_powered_by is false', () => {
    bootMock.show_powered_by = false
    const w = mount(ProductCredit)
    expect(w.find('[data-testid=powered-by]').exists()).toBe(false)
    expect(w.text()).not.toContain('Powered by')
  })
})
