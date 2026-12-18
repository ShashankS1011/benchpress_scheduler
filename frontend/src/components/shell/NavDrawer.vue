<script setup lang="ts">
// The navigation drawer below 1024 px (44-ux-spec.md section 2.1): a UiDrawer (Reka Dialog, APG modal dialog) from the
// inline start, 288 px (at most 85% of the screen), with the same head and screens as the sidebar. Focus goes to the
// current screen on open, Tab stays inside, Escape and the backdrop close it, focus returns to the menu button
// (sidebar-toggle), and it closes when a screen is picked. It slides by transform over --dur-long (UiDrawer), at once
// under reduced motion. AppShell loads this file only below 1024 px, so the guest shell never downloads it.
import ProductCredit from '@/components/common/ProductCredit.vue'
import { nextTick } from 'vue'
import { __ } from '@/i18n'
import { closeNav, layout } from '@/stores/layout'
import { UiDrawer } from '@/components/ui'
import AppNav from './AppNav.vue'
import GettingStarted from './GettingStarted.vue'
import BrandHome from './BrandHome.vue'

/** On open, focus the current screen in the list (else the first one), not the close button. */
function focusCurrent(e: Event) {
  e.preventDefault()
  nextTick(() => {
    const sheet = document.querySelector('[data-testid="nav-drawer"]')
    const target = (sheet?.querySelector('[aria-current="page"]') || sheet?.querySelector('nav a')) as HTMLElement | null
    target?.focus()
  })
}
/** On close, focus goes back to the menu button, also when the drawer was opened by a pointer. */
function focusToggle(e: Event) {
  const toggle = document.querySelector('[data-testid="sidebar-toggle"]') as HTMLElement | null
  if (!toggle) return
  e.preventDefault()
  toggle.focus()
}
</script>

<template>
  <UiDrawer
    v-model:open="layout.navOpen"
    side="start"
    size="sm"
    :title="__('Menu')"
    :close-label="__('Close menu')"
    close-testid="sidebar-collapse"
    data-testid="nav-drawer"
    @open-auto-focus="focusCurrent"
    @close-auto-focus="focusToggle"
  >
    <template #header>
      <BrandHome />
    </template>
    <AppNav @navigate="closeNav" />
    <div class="mt-6"><GettingStarted @started="closeNav" /></div>
    <ProductCredit class="mt-4 px-1 text-xs text-ink-2" />
  </UiDrawer>
</template>
