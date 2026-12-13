<script setup lang="ts">
// Setup links on the Google key form (PR #3; Benchpress staff only, like the form itself): the Google Cloud console
// pages where the OAuth client is made, and the setup guide in this repository (docs/INTEGRATIONS.md, section 2).
// Each is a UiLink that opens in a new tab and says so to screen readers.
import { computed } from 'vue'
import { __ } from '@/i18n'
import { UiLink } from '@/components/ui'

const props = defineProps<{ provider: string }>()

const GUIDE = 'https://github.com/Venkateshvenki404224/benchpress_scheduler/blob/develop/docs/INTEGRATIONS.md'

const links = computed(() =>
  props.provider === 'google'
    ? [
        { key: 'google-apis', label: __('Turn on Calendar and Gmail APIs'), href: 'https://console.cloud.google.com/apis/library' },
        { key: 'google-consent', label: __('OAuth consent screen'), href: 'https://console.cloud.google.com/apis/credentials/consent' },
        { key: 'google-credentials', label: __('Create the OAuth client'), href: 'https://console.cloud.google.com/apis/credentials' },
        { key: 'guide', label: __('Setup guide'), href: GUIDE + '#2-google-client' },
      ]
    : [],
)
</script>

<template>
  <nav class="flex flex-wrap gap-x-5 gap-y-1 text-sm" :aria-label="__('Setup links')" :data-testid="'setup-links-' + provider">
    <UiLink v-for="l in links" :key="l.key" :href="l.href" external standalone class="gap-1" :data-testid="'setup-link-' + l.key">
      {{ l.label }}<span class="lucide-external-link size-3.5 shrink-0" aria-hidden="true"></span>
    </UiLink>
  </nav>
</template>
