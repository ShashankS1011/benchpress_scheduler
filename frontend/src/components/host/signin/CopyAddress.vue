<script setup lang="ts">
// One value to copy (a redirect address, an OAuth address, a client ID or secret): a read-only field cut visually,
// never scrolling the page sideways, with its own Copy button. Copy reads "Copied" for 4 s, announced politely; a
// blocked clipboard selects the value and says so (ux spec 44 section 6.18), as RedirectUris does for its list.
import { ref, useId } from 'vue'
import { __ } from '@/i18n'
import { UiButton, UiInput } from '@/components/ui'
import { copyText } from '@/components/host/eventtype/clipboard'

const props = defineProps<{ label: string; value: string; help?: string; hideLabel?: boolean; testid?: string }>()

const id = useId()
const copied = ref(false)
const failed = ref(false)
let timer: number | undefined

async function copy() {
  window.clearTimeout(timer)
  failed.value = !(await copyText(props.value))
  copied.value = !failed.value
  if (copied.value) timer = window.setTimeout(() => (copied.value = false), 4000)
  else {
    const input = document.getElementById(id) as HTMLInputElement | null
    input?.focus()
    input?.select()
  }
}
</script>

<template>
  <div class="grid min-w-0 gap-1">
    <div class="flex min-w-0 items-end gap-2">
      <div class="min-w-0 flex-1">
        <UiInput
          :id="id"
          :model-value="value"
          readonly
          class="font-mono text-xs"
          :label="label"
          :hide-label="hideLabel"
          :aria-describedby="help ? id + '-help' : undefined"
          spellcheck="false"
          :data-testid="testid"
          @focus="($event.target as HTMLInputElement).select()"
        />
      </div>
      <span aria-live="polite">
        <UiButton
          :icon="copied ? 'lucide-check' : 'lucide-copy'"
          :label="copied ? __('Copied') : __('Copy')"
          :aria-label="copied ? __('Copied') : __('Copy {0}', [label])"
          :data-testid="testid ? testid + '-copy' : undefined"
          @click="copy"
        />
      </span>
    </div>
    <p v-if="help" :id="id + '-help'" class="text-sm text-ink-2">{{ help }}</p>
    <p v-if="failed" role="status" class="text-sm text-ink-2">{{ __('Could not copy. Select the text and copy it yourself.') }}</p>
  </div>
</template>
