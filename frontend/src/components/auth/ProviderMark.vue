<script setup lang="ts">
// A sign-in provider's mark (design.md §6): the provider's own image; a single-colour mark (GitHub's is drawn in a
// near-black that disappears on the dark page) as a mask filled with ink; a key for a provider with no image
// (Keycloak, a Custom provider without an icon or with a font class). Decorative: the button or row names it.
import { computed } from 'vue'

const props = defineProps<{ icon?: string | null }>()

const SINGLE_COLOUR = /\/github\.svg$/
const image = computed(() => (props.icon && /^(\/(?!\/)|https:\/\/)/.test(props.icon) ? props.icon : ''))
const masked = computed(() => !!image.value && SINGLE_COLOUR.test(image.value))
</script>

<template>
  <span v-if="!image" class="lucide-key-round size-5 shrink-0 text-ink-2" aria-hidden="true" data-mark="key"></span>
  <span
    v-else-if="masked"
    class="size-5 shrink-0 bg-ink [mask-image:var(--mark)] [mask-position:center] [mask-repeat:no-repeat] [mask-size:contain]"
    :style="{ '--mark': `url('${image}')` }"
    aria-hidden="true"
    data-mark="mask"
  ></span>
  <img v-else :src="image" alt="" width="20" height="20" class="size-5 shrink-0 object-contain" data-mark="image" />
</template>
