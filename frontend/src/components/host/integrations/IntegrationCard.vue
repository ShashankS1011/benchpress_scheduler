<script setup lang="ts">
// One provider card (ux spec 44 section 6.9): the provider name (h3) with its parts under it and the state badge at
// the inline end, the line, then the page's body slot and the actions row. A paper-2 panel with a hairline (UiPanel).
// The badge word comes only from the card's `state` (state.ts), unless the page passes an override.
// Cards stay short (owner, 11 Dec 2026): name, badge, one line and the buttons. Longer settings (keys,
// webhooks) open in a dialog. Every card in a row has the same height, with its buttons along the bottom.
// The badge sits in the header row beside the name at every width (48 M8): a long parts line wraps under the name
// instead of pushing the badge onto its own line, so every card reads alike.
import { computed } from 'vue'
import { __ } from '@/i18n'
import { UiBadge, UiPanel } from '@/components/ui'
import { badgeOf, lineOf, PART_LABEL, PROVIDER_NAME, type Card } from './state'

const props = defineProps<{ card: Card; isAdmin: boolean; badgeOverride?: { label: string; tone: string }; lineOverride?: string }>()
const badge = computed(() => props.badgeOverride || badgeOf(props.card.state))
const line = computed(() => props.lineOverride ?? lineOf(props.card, props.isAdmin))
const name = computed(() => PROVIDER_NAME[props.card.provider] || props.card.provider)
// The parts line under the name, left out when it only repeats the name (Webhooks).
const parts = computed(() => {
  const t = props.card.parts.map((p) => __(PART_LABEL[p] || p)).join(', ')
  return t === name.value ? '' : t
})
const headingId = computed(() => 'ic-' + props.card.provider + (props.card.scope || ''))
const ICON: Record<string, string> = {
  google: 'lucide-calendar',
  jitsi: 'lucide-video',
  webhooks: 'lucide-webhook',
}
</script>

<template>
  <UiPanel as="section" fill :aria-labelledby="headingId" :data-testid="'card-' + card.provider" :data-state="card.state">
    <template #header>
      <div class="flex w-full min-w-0 items-start gap-2.5">
        <span class="mt-0.5 size-5 shrink-0 text-ink-2" :class="ICON[card.provider] || 'lucide-plug'" aria-hidden="true"></span>
        <div class="min-w-0 flex-1">
          <h3 :id="headingId" class="text-md font-semibold text-ink">{{ name }}</h3>
          <p v-if="parts" class="text-sm text-ink-2" data-testid="card-parts">{{ parts }}</p>
        </div>
        <UiBadge class="shrink-0" :tone="badge.tone" :label="badge.label" data-testid="card-badge" />
      </div>
    </template>
    <div class="flex flex-1 flex-col gap-4">
      <p v-if="line" class="text-sm text-ink-2" data-testid="card-line">{{ line }}</p>
      <slot />
      <div v-if="$slots.actions" class="mt-auto flex flex-wrap items-start gap-2 pt-1"><slot name="actions" /></div>
    </div>
  </UiPanel>
</template>
