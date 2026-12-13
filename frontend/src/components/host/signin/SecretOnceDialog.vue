<script setup lang="ts">
// An OAuth app's client secret, shown once (design.md §5.5): right after Create or New secret. The webhook secret
// pattern (integrations/SecretDialog.vue) with this screen's words: not closed by Escape or a click outside; Copy;
// "I have saved it". The value lives only in the parent while the dialog is open.
import { __ } from '@/i18n'
import { UiButton, UiDialog } from '@/components/ui'
import CopyAddress from './CopyAddress.vue'

defineProps<{ open: boolean; secret: string }>()
const emit = defineEmits<{ 'update:open': [boolean] }>()
</script>

<template>
  <UiDialog
    :open="open"
    :title="__('Copy the client secret')"
    :description="__('This is the only time it is shown. Give it to the app\'s developer. If it is lost, make a new one with New secret.')"
    icon="lucide-key-round"
    tone="warning"
    :dismissible="false"
    :show-close="false"
    size="md"
    data-testid="oauth-secret-dialog"
    @update:open="(value: boolean) => emit('update:open', value)"
  >
    <div class="grid gap-4">
      <CopyAddress :label="__('Client secret')" :value="secret" testid="oauth-secret-value" />
      <div class="flex justify-end">
        <UiButton variant="primary" :label="__('I have saved it')" data-testid="oauth-secret-done" @click="emit('update:open', false)" />
      </div>
    </div>
  </UiDialog>
</template>
