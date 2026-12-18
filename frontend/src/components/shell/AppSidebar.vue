<script setup lang="ts">
// The sidebar, 1024 px and wider (44-ux-spec.md section 2.1): 240 px at the inline start, paper ground, a hairline on
// its inline end. Head 56 px (the header's height, so the two line up), then the screens with text labels. It never
// collapses to a rail and nothing animates its width. Below 1024 px the same head and list open in a UiDrawer
// (AppShell). The person's name and role live in the user menu. Getting started (the product tours) sits at the foot.
import ProductCredit from '@/components/common/ProductCredit.vue'
import AppNav from './AppNav.vue'
import BrandHome from './BrandHome.vue'
import GettingStarted from './GettingStarted.vue'
</script>

<template>
  <div class="fixed inset-y-0 start-0 z-sticky flex w-60 flex-col border-e border-line bg-paper" data-testid="sidebar">
    <div class="flex h-14 shrink-0 items-center px-4">
      <BrandHome />
    </div>
    <div class="min-h-0 flex-1 overflow-y-auto overscroll-contain px-3 pb-6 pt-2">
      <AppNav />
    </div>
    <div class="shrink-0 px-3 pb-3 pt-2">
      <GettingStarted />
      <ProductCredit class="mt-3 px-1 text-xs text-ink-2" />
    </div>
  </div>
</template>
