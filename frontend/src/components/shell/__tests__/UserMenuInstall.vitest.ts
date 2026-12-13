// @vitest-environment jsdom
// "Install app" in the user menu shows the app's own icon (the one the installed app gets), not a generic download
// icon (owner, 13 Dec 2026), and only while the browser offers the install.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { defineComponent, h } from 'vue'

vi.mock('@/stores/apps', () => ({ apps: { list: [], loaded: true }, loadApps: () => Promise.resolve() }))

const Page = defineComponent({ render: () => h('div') })

async function openMenu() {
  const { pwa } = await import('@/stores/pwa')
  pwa.canInstall = true
  pwa.standalone = false
  const UserMenu = (await import('../UserMenu.vue')).default
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Page }] })
  router.push('/')
  await router.isReady()
  const w = mount(UserMenu, { attachTo: document.body, global: { plugins: [router] } })
  await flushPromises()
  const trigger = document.querySelector('[data-testid=user-menu]') as HTMLElement
  trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
  await flushPromises()
  return w
}

describe('Install app', () => {
  it('shows the app icon on the menu item', async () => {
    const w = await openMenu()
    const item = document.querySelector('[data-testid=install-app]') as HTMLElement
    expect(item).not.toBeNull()
    expect(item.textContent).toContain('Install app')
    expect(item.querySelector('img')?.getAttribute('src')).toBe('/assets/benchpress_scheduler/images/benchpress-scheduler-192.png')
    w.unmount()
  })
})
