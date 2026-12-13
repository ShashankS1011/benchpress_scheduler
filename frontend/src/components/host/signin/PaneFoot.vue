<script setup lang="ts">
// The pinned action bar of a page inside the Settings pane (the Custom provider and OAuth app pages), the same place
// as the assignment rule page's: teleported under the pane (`#settings-pane-foot`, SettingsDialog.vue), outside the
// part that scrolls, so no field ever shows under it. The pane keeps the bar's height as scroll-padding-bottom, so a
// focused field never ends up under it. Outside Settings it sticks to the bottom.
import { onBeforeUnmount, onMounted, ref } from 'vue'

defineOptions({ inheritAttrs: false })

const target = ref<HTMLElement | null>(document.getElementById('settings-pane-foot'))
const bar = ref<HTMLElement | null>(null)
let pane: HTMLElement | null = null
let observer: ResizeObserver | undefined

onMounted(() => {
  pane = document.querySelector<HTMLElement>('[data-testid="settings-pane"]')
  const pad = () => {
    if (pane && bar.value) pane.style.scrollPaddingBottom = `calc(${bar.value.offsetHeight}px + var(--space-md))`
  }
  pad()
  if (typeof ResizeObserver !== 'undefined' && bar.value) {
    observer = new ResizeObserver(pad)
    observer.observe(bar.value)
  }
})
onBeforeUnmount(() => {
  observer?.disconnect()
  if (pane) pane.style.scrollPaddingBottom = ''
})
</script>

<template>
  <Teleport :to="target || 'body'" :disabled="!target" defer>
    <div ref="bar" class="border-t border-line bg-paper-2" :class="target ? '' : 'sticky bottom-0 z-[1] -mx-4 mt-6 md:-mx-8'" v-bind="$attrs">
      <div class="mx-auto flex w-full max-w-4xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 md:px-8">
        <div class="w-full min-w-0 sm:me-auto sm:w-auto"><slot name="status" /></div>
        <div class="flex w-full gap-2 sm:ms-auto sm:w-auto"><slot /></div>
      </div>
    </div>
  </Teleport>
</template>
