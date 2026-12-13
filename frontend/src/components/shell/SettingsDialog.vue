<script setup lang="ts">
// The Settings dialog (owner, 11 Dec 2026, after Frappe Helpdesk's settings): opened from "Settings" in the user menu,
// a large UiDialog (Reka Dialog, size 'screen', bare) with the sections down the inline start, grouped (Account;
// Workspace for admins; Integrations) and the chosen section's screen beside them. Sections: lib/settings.ts.
// The address drives it: `?settings=<key>` on the screen that is open, so that screen stays behind the dialog,
// a refresh keeps it open and a link (the dashboard's set-up steps, an email's Integrations link) opens it. Picking a
// section replaces the address (Back then closes the dialog instead of walking through sections); closing goes back
// when the entry before is the same screen without the dialog, else replaces the address.
// Reka: https://reka-ui.com/docs/components/dialog (through UiDialog)
// APG: https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/ ; the section list is a navigation landmark of links
//   with aria-current="page" (https://www.w3.org/WAI/ARIA/apg/patterns/landmarks/examples/navigation.html).
// Keyboard: Tab moves through the section links, then the section's controls, then Close; Escape closes the dialog
//   (or only the dialog opened on top of it); focus returns to where it was.
// Below 768 px the sections become one scrolling row above the screen; the group names stay for assistive
// technology (each list is labelled by its group name). The row fades out at an edge with more sections past it, so
// it shows that it scrolls (53-design-review R1-10). Below 640 px a section's UiPanels lose their border, radius and
// ground and are parted by a hairline and their heading, so the dialog holds no card in a card (DESIGN.md).
// `settings-pane-foot` under the pane holds a section's pinned action bar (Teleport target; Assignment rules' rule page,
// Option C), so the bar stays outside the scrolling area.
import ProductCredit from '@/components/common/ProductCredit.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { __ } from '@/i18n'
import { UiDialog, UiLink } from '@/components/ui'
import { isAdmin, isSystemManager } from '@/stores/session'
import { settingsGroups, settingsSection, type SettingsKey } from '@/lib/settings'
import { settingsClosed, settingsTo } from '@/lib/settingsLink'

const PAGES: Record<SettingsKey, Component> = {
  profile: defineAsyncComponent(() => import('@/pages/host/Settings.vue')),
  workspace: defineAsyncComponent(() => import('@/pages/host/Workspace.vue')),
  branding: defineAsyncComponent(() => import('@/pages/host/Branding.vue')),
  email: defineAsyncComponent(() => import('@/pages/host/EmailSettings.vue')),
  people: defineAsyncComponent(() => import('@/pages/host/People.vue')),
  'assignment-rules': defineAsyncComponent(() => import('@/pages/host/AssignmentRules.vue')),
  integrations: defineAsyncComponent(() => import('@/pages/host/Integrations.vue')),
  'activity-log': defineAsyncComponent(() => import('@/pages/host/IntegrationLog.vue')),
  system: defineAsyncComponent(() => import('@/pages/host/SystemSettings.vue')),
  'sign-in': defineAsyncComponent(() => import('@/pages/host/SignInSettings.vue')),
  'oauth-apps': defineAsyncComponent(() => import('@/pages/host/OAuthApps.vue')),
}

const route = useRoute()
const router = useRouter()
const section = computed(() => settingsSection(route.query.settings))
const page = computed(() => (section.value ? PAGES[section.value.key] : null))
const groups = computed(() => settingsGroups(isAdmin(), isSystemManager()))

// The phone row's scroll cue: is there more of the row before (start) or after (end) what shows? scrollLeft runs
// negative in a right-to-left page, so the distance is taken as a size.
const strip = ref<HTMLElement | null>(null)
const more = ref({ start: false, end: false })
function measure() {
  const el = strip.value
  if (!el) return
  const max = el.scrollWidth - el.clientWidth
  const pos = Math.abs(el.scrollLeft)
  more.value = { start: max > 1 && pos > 1, end: max > 1 && pos < max - 1 }
}
const FADE = {
  end: '[mask-image:linear-gradient(to_right,currentColor_calc(100%-2.5rem),transparent)] rtl:[mask-image:linear-gradient(to_left,currentColor_calc(100%-2.5rem),transparent)]',
  start: '[mask-image:linear-gradient(to_left,currentColor_calc(100%-2.5rem),transparent)] rtl:[mask-image:linear-gradient(to_right,currentColor_calc(100%-2.5rem),transparent)]',
  both: '[mask-image:linear-gradient(to_right,transparent,currentColor_2.5rem,currentColor_calc(100%-2.5rem),transparent)]',
}
const fade = computed(() => (more.value.start && more.value.end ? FADE.both : more.value.end ? FADE.end : more.value.start ? FADE.start : ''))
let resize: ResizeObserver | undefined

// On open, focus moves to the open section's link (not the first one) and, in the phone row, scrolls it into view.
// Reka focuses the first link as the dialog mounts; this runs right after.
onMounted(() => {
  window.setTimeout(() => {
    const el = document.querySelector<HTMLElement>('[data-testid="settings-nav"] [aria-current="page"]')
    el?.focus({ preventScroll: true })
    el?.scrollIntoView({ block: 'nearest', inline: 'center' })
    measure()
  }, 60)
  if (typeof ResizeObserver !== 'undefined') {
    resize = new ResizeObserver(measure)
    if (strip.value) resize.observe(strip.value)
  }
})
onBeforeUnmount(() => resize?.disconnect())

function close() {
  const target = router.resolve(settingsClosed())
  const back = (window.history.state as { back?: string } | null)?.back
  if (back && back === target.fullPath) router.back()
  else router.replace(target)
}

const ITEM =
  'flex min-h-9 shrink-0 items-center gap-2.5 whitespace-nowrap rounded-control px-3 text-sm font-medium hover:bg-sunk aria-[current=page]:bg-paper-2 aria-[current=page]:font-semibold aria-[current=page]:text-ink aria-[current=page]:shadow-1 [@media(pointer:coarse)]:min-h-11'
</script>

<template>
  <UiDialog
    :open="!!section"
    size="screen"
    bare
    :title="__('Settings')"
    :description="section ? __(section.label) : undefined"
    data-testid="settings-dialog"
    @update:open="(v: boolean) => !v && close()"
  >
    <div class="flex min-h-0 flex-1 flex-col md:flex-row">
      <nav
        :aria-label="__('Settings sections')"
        class="shrink-0 border-b border-line bg-paper pe-14 md:w-60 md:overflow-y-auto md:border-b-0 md:border-e md:pe-0"
        data-testid="settings-nav"
      >
        <!-- Below 768 px the end gap sits on the nav, not on the scrolling strip: padding inside a scroller only shows
             once it is scrolled to the end, so links slid under the Close button (end-3, up to 44 px wide under a
             coarse pointer; 12 + 44 = pe-14). Now no link target overlaps Close (WCAG 2.5.8; 53-design-review §9). -->
        <div
          ref="strip"
          class="flex gap-1 overflow-x-auto py-2 pe-3 ps-3 md:block md:space-y-5 md:overflow-visible md:p-3 md:pt-5 md:[mask-image:none]"
          :class="fade"
          data-testid="settings-strip"
          @scroll.passive="measure"
        >
          <div v-for="g in groups" :key="g.label" class="flex shrink-0 md:block">
            <p :id="'settings-group-' + g.label.toLowerCase().replace(/\s+/g, '-')" class="sr-only px-3 pb-1.5 text-xs font-medium text-ink-2 md:not-sr-only md:block">
              {{ __(g.label) }}
            </p>
            <ul class="flex gap-1 md:flex-col md:gap-0.5" :aria-labelledby="'settings-group-' + g.label.toLowerCase().replace(/\s+/g, '-')">
              <li v-for="s in g.sections" :key="s.key" class="shrink-0">
                <UiLink
                  :to="settingsTo(s.key)"
                  replace
                  plain
                  tone="muted"
                  :class="ITEM"
                  :aria-current="section?.key === s.key ? 'page' : undefined"
                  :data-testid="'settings-nav-' + s.key"
                >
                  <span class="size-4 shrink-0" :class="s.icon" aria-hidden="true"></span>
                  <span>{{ __(s.label) }}</span>
                </UiLink>
              </li>
            </ul>
          </div>
        </div>
        <div class="hidden px-3 pt-4 md:block"><WatchVideo video="settings" size="sm" /></div>
        <p class="hidden px-4 pb-4 pt-6 text-xs text-ink-2 md:block"><ProductCredit /></p>
      </nav>
      <div class="flex min-h-0 min-w-0 flex-1 flex-col">
        <div class="min-h-0 flex-1 overflow-y-auto" data-testid="settings-pane">
          <div
            class="mx-auto w-full max-w-4xl px-4 pb-8 pt-6 md:px-8 md:pt-12 max-sm:[&_[data-ui=panel]>*]:px-0 max-sm:[&_[data-ui=panel]]:rounded-none max-sm:[&_[data-ui=panel]]:border-x-0 max-sm:[&_[data-ui=panel]]:border-b-0 max-sm:[&_[data-ui=panel]]:bg-transparent"
          >
            <component :is="page" v-if="page && section" :key="section.key" />
          </div>
        </div>
        <!-- A section's pinned action bar (the assignment rule page's Cancel and Save) is teleported here: under the
             pane, outside the part that scrolls, so no field ever shows under it. Empty for every other section. -->
        <div id="settings-pane-foot" class="shrink-0 empty:hidden" data-testid="settings-pane-foot"></div>
      </div>
    </div>
  </UiDialog>
</template>
