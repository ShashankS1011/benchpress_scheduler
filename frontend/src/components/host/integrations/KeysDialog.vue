<script setup lang="ts">
// The key dialog of the workspace Google card (ux spec 44 section 6.9; plan 40 D-06): UiDialog around the
// ClientForm (UiForm). System Managers only; the description says who enters the keys (ADM-06, section 3.6) and names
// nobody (D-30). Saving closes the dialog and hands the new card to the page. The provider's note (not yet verified
// live: the card's `notes`) sits at the top of the dialog, not on the card (owner, 11 Dec 2026: the card stays short).
import { __ } from '@/i18n'
import { UiDialog } from '@/components/ui'
import ClientForm from './ClientForm.vue'
import { KEYS_DIALOG_NOTE, type Card } from './state'

defineProps<{ open: boolean; card: Card | null }>()
const emit = defineEmits<{ 'update:open': [boolean]; saved: [Card] }>()

function onSaved(card: Card) {
  emit('saved', card)
  emit('update:open', false)
}
</script>

<template>
  <UiDialog
    :open="open && !!card"
    :title="__('Google keys')"
    :description="__(KEYS_DIALOG_NOTE)"
    size="lg"
    :data-testid="card ? 'keys-dialog-' + card.provider : undefined"
    @update:open="(v: boolean) => emit('update:open', v)"
  >
    <p v-if="card?.notes" class="mb-5 rounded-surface bg-warn-soft p-3 text-sm text-ink" data-testid="keys-note">
      <span class="lucide-triangle-alert me-1.5 inline-block size-4 align-[-3px] text-warn" aria-hidden="true"></span>{{ card.notes }}
    </p>
    <ClientForm v-if="card" :key="card.provider" :card="card" @saved="onSaved" @cancel="emit('update:open', false)" />
  </UiDialog>
</template>
