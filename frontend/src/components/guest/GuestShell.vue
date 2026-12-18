<script setup lang="ts">
// Frame of every public page (owner fe2; plan 40 G-01, ux spec §4.1 items 1 and 7, §7.2).
// Normal view: a 56 px header with the tenant logo (or the organisation name), the content on the paper ground,
// a small footer (Privacy, "Powered by"). Logo, name and light/dark follow the Branding record (stores/branding.ts).
// Embed view (/book/e/... or ?embed=1): no header or footer chrome, and the height goes to the parent page as
// {type:'benchpress:resize', height} (unchanged message; embed.js checks origin and source) on load and on every
// size change. The height is max(bottom of this root, bottom of the lowest open popup): in an embed UiProvider
// teleports every popup into this root (GUEST_ROOT_SELECTOR, keep data-testid="guest-shell" on it) and the kit's
// popup registry (components/ui/popups.ts) says which are open, so the frame grows while a zone list is open.
// Inside the frame the poppers flip or shrink to the frame's own viewport first (avoidCollisions, collisionPadding 8,
// list height capped at the available height); the frame grows only for a popup still placed below the content.
// Checked on every /book/e/ twin, inline and capped at 480 px (T-33, qa/shots/ui-redesign/t33/).
// Offline: a banner keeps the visitor informed; the page below stays usable.
// <html lang> and dir follow the boot key `lang` (T-24 sends it; until then boot.ts falls back to 'en').
import ProductCredit from '@/components/common/ProductCredit.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { boot } from '@/boot'
import { __ } from '@/i18n'
import { logoUrl, markUrl, orgName, theme, toggleTheme } from '@/stores/branding'
import { connection } from '@/stores/ui'
import { postToParent } from '@/lib/parent'
import { UiButton, UiLink } from '@/components/ui'
import { dirOf } from '@/components/ui/UiProvider.vue'
import { openPopups, popupsBottom } from '@/components/ui/popups'
import { safeUrl, useIsEmbed, useNoindex } from './guestKit'

const props = withDefaults(defineProps<{ noindex?: boolean; wide?: boolean }>(), { noindex: false, wide: false })

const embed = useIsEmbed()
// The embed is never for search engines; secret event types, confirmation and manage pages pass noindex.
useNoindex(() => embed || props.noindex)

// The page language: what the server says (boot.lang), never a guess.
const lang = boot.lang || 'en'
document.documentElement.lang = lang
document.documentElement.dir = dirOf(lang)

const root = ref<HTMLElement | null>(null)
const main = ref<HTMLElement | null>(null)
const logo = computed(() => safeUrl(logoUrl()))
const mark = computed(() => safeUrl(markUrl()))
const privacy = computed(() => safeUrl(boot.privacy_url))
// R1-06: the wide measure is 64rem, so the booking page's three columns (summary, month, times) each fit their content.
const measure = computed(() => (props.wide ? 'max-w-[64rem]' : 'max-w-[40rem]'))
// R1-02 (CEO ruling on the owner's 12 Dec answer "Dark by default, keep light"): the page opens dark, and the invitee,
// who has no user menu, switches to light here. The choice is kept in this browser (stores/branding.ts). Not in an embed.
const themeLabel = computed(() => (theme.dark ? __('Switch to light') : __('Switch to dark')))

// Container widths for the w2 / w3 variants (tailwind.config.js): an inline embed in a wide frame lays out like the
// full page, which viewport breakpoints cannot do.
let sizer: ResizeObserver | null = null
function sizeClasses() {
  const w = main.value?.getBoundingClientRect().width || 0
  root.value?.classList.toggle('bp-w2', w >= 640)
  root.value?.classList.toggle('bp-w3', w >= 880)
}

/** Bottom of the content in px from the top of the document: the root, or an open popup that reaches lower. */
function contentBottom(): number {
  if (!root.value) return 0
  const rootBottom = root.value.getBoundingClientRect().bottom + (window.scrollY || 0)
  return Math.ceil(Math.max(rootBottom, popupsBottom()))
}

let observer: ResizeObserver | null = null
let mutations: MutationObserver | null = null
let popupWatch: MutationObserver | null = null
let popupSizes: ResizeObserver | null = null
let frame = 0
let last = 0
function postHeight() {
  if (!embed || window.parent === window || !root.value) return
  const height = contentBottom()
  if (!height || height === last) return
  last = height
  postToParent({ type: 'benchpress:resize', height })
}
/** A popup is placed one frame after it mounts (floating position), so measure again on the next frames. */
function postSoon() {
  postHeight()
  window.cancelAnimationFrame(frame)
  frame = window.requestAnimationFrame(() => {
    postHeight()
    frame = window.requestAnimationFrame(postHeight)
  })
}
/** Follow every open popup: its size, and the style its floating wrapper gets when it is placed or flips. */
function followPopups() {
  popupWatch?.disconnect()
  popupSizes?.disconnect()
  for (const el of openPopups) {
    if (typeof MutationObserver !== 'undefined') {
      popupWatch ||= new MutationObserver(postHeight)
      popupWatch.observe(el, { attributes: true, attributeFilter: ['style'] })
      if (el.parentElement) popupWatch.observe(el.parentElement, { attributes: true, attributeFilter: ['style'] })
    }
    if (typeof ResizeObserver !== 'undefined') {
      popupSizes ||= new ResizeObserver(postHeight)
      popupSizes.observe(el)
    }
  }
  postSoon()
}
// Grows the frame while a popup is open and shrinks it back when the popup closes.
watch(() => openPopups.size, () => embed && followPopups(), { flush: 'post' })

onMounted(() => {
  sizeClasses()
  if (typeof ResizeObserver !== 'undefined' && main.value) {
    sizer = new ResizeObserver(sizeClasses)
    sizer.observe(main.value)
  }
  if (!embed) return
  document.documentElement.classList.add('bp-embed')
  postHeight()
  window.addEventListener('load', postHeight)
  if (typeof ResizeObserver !== 'undefined' && root.value) {
    observer = new ResizeObserver(postHeight)
    observer.observe(root.value)
  }
  // ResizeObserver reports on the next frame; a DOM change is reported as soon as Vue has patched it, so the parent
  // never keeps the height of the empty loading shell while the real content is already there.
  if (typeof MutationObserver !== 'undefined' && root.value) {
    mutations = new MutationObserver(postHeight)
    mutations.observe(root.value, { childList: true, subtree: true })
  }
  if (openPopups.size) followPopups()
})
onBeforeUnmount(() => {
  sizer?.disconnect()
  observer?.disconnect()
  mutations?.disconnect()
  popupWatch?.disconnect()
  popupSizes?.disconnect()
  window.cancelAnimationFrame(frame)
  window.removeEventListener('load', postHeight)
})
</script>

<template>
  <div
    ref="root"
    class="flex flex-col overflow-x-clip bg-paper text-md text-ink"
    :class="embed ? '' : 'min-h-dvh'"
    data-testid="guest-shell"
    :data-embed="embed ? '1' : '0'"
  >
    <div
      v-if="connection.offline"
      role="status"
      aria-live="polite"
      class="flex min-h-11 items-center justify-center gap-2 border-b border-line bg-warn-soft px-4 py-2 text-center text-sm text-ink"
      data-testid="offline-banner"
    >
      <span class="lucide-wifi-off size-4 shrink-0 text-warn" aria-hidden="true"></span>
      <span
        ><strong class="font-semibold">{{ __('You are offline.') }}</strong> {{ __('Your answers are kept.') }}</span
      >
    </div>

    <!-- T-51 (finish review, booking 3): header, main and footer share one measure box with the same 16 px inline
         padding, so the logo, the page's card and the footer start on one left edge. -->
    <header v-if="!embed" class="border-b border-line" data-testid="guest-header">
      <div class="mx-auto flex h-14 w-full items-center gap-3 px-4" :class="measure">
        <img v-if="logo" :src="logo" :alt="orgName()" class="h-auto max-h-8 w-auto max-w-40 object-contain" />
        <template v-else>
          <img v-if="mark" :src="mark" alt="" class="size-6 shrink-0 rounded-control object-contain" />
          <span class="min-w-0 truncate text-md font-semibold text-ink">{{ orgName() }}</span>
        </template>
        <!-- Neutral, not the tenant colour: the header carries no accent fill (guest.vitest 'no tenant-colour fill'). -->
        <UiButton
          variant="secondary"
          :icon="theme.dark ? 'lucide-moon' : 'lucide-sun'"
          :aria-label="themeLabel"
          class="ms-auto shrink-0"
          data-testid="guest-theme-toggle"
          @click="toggleTheme"
        />
      </div>
    </header>

    <main ref="main" class="mx-auto w-full min-w-0 flex-1 px-4 py-6 w2:py-8" :class="measure">
      <slot />
    </main>

    <footer
      v-if="!embed"
      class="mx-auto flex w-full flex-wrap items-center justify-between gap-x-6 gap-y-1 px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-2 text-sm text-ink-2"
      :class="measure"
    >
      <UiLink v-if="privacy" :href="privacy" external standalone tone="muted" class="min-h-11">{{ __('Privacy') }}</UiLink>
      <ProductCredit class="py-3" />
    </footer>
    <ProductCredit v-else class="px-4 pb-3 text-center text-xs text-ink-2" />
  </div>
</template>
