<script setup lang="ts">
// "Copy request" on the workspace Google card for a Scheduler Admin who is not a System Manager (ux spec 44
// sections 3.2 step 2, 3.6 and 6.18; plan 40 D-06): puts the ready message for a System Manager on the clipboard. The
// button reads "Request copied" for 4 s and the line under it says where to send it (polite). A blocked clipboard
// shows the message in a read-only text area, selected, to copy by hand. No toast. Names nobody (D-30).
import { computed, nextTick, ref } from 'vue'
import { __ } from '@/i18n'
import { UiButton, UiTextarea } from '@/components/ui'
import { useCopy } from '@/components/host/eventtype/clipboard'
import { KEYS_REQUEST } from './state'

const props = defineProps<{ provider: string }>()
const { copied, failed, copy } = useCopy()
const box = ref<HTMLElement | null>(null)
const site = typeof window !== 'undefined' ? window.location.host : ''
const message = computed(() => __(KEYS_REQUEST, [site]))
const sent = ref(false)

async function run() {
  sent.value = await copy(message.value)
  if (!sent.value) {
    await nextTick()
    const ta = box.value?.querySelector('textarea')
    ta?.focus()
    ta?.select()
  }
}
</script>

<template>
  <div class="grid gap-2" :data-testid="'keys-request-' + props.provider">
    <!-- No aria-live wrapper round the button: a live region stays exposed while a dialog hides the page (Reka's
         hideOthers keeps [aria-live]), so the button leaked out from under the Webhooks dialog. The
         "Send it to ..." status line below already announces the copy. -->
    <span class="justify-self-start">
      <UiButton
        :icon="copied ? 'lucide-check' : 'lucide-copy'"
        :label="copied ? __('Request copied') : __('Copy request')"
        :data-testid="'copy-request-' + props.provider"
        @click="run"
      />
    </span>
    <p v-if="sent" role="status" class="text-sm text-ink-2">{{ __('Send it to your System Manager or to Benchpress support.') }}</p>
    <div v-if="failed" ref="box" class="grid gap-2">
      <p role="status" class="text-sm text-ink-2">{{ __('Could not copy. Select the text below and copy it yourself.') }}</p>
      <UiTextarea :model-value="message" readonly :rows="5" :label="__('Request')" hide-label :data-testid="'keys-request-text-' + props.provider" />
    </div>
  </div>
</template>
