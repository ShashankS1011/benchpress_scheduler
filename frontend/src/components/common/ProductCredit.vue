<script setup lang="ts">
// "Powered by Benchpress Scheduler", linked to the product site (lib/product.ts; owner, 12 Dec 2026). Shown on
// the booking pages and embeds, the sign-in pages and inside the app, following the Scheduler Settings
// "show_powered_by" switch (on by default; only an explicit false hides it); quiet, so the workspace's own
// brand leads. This component renders its own wrapper paragraph, so when the credit is hidden no empty
// padded line is left behind; callers pass their spacing and text classes through to that wrapper.
import { boot } from '@/boot'
import { UiLink } from '@/components/ui'
import { __ } from '@/i18n'
import { PRODUCT_NAME, PRODUCT_URL } from '@/lib/product'
</script>

<template>
  <p v-if="boot.show_powered_by !== false" data-testid="powered-by">
    {{ __('Powered by') }}
    <UiLink :href="PRODUCT_URL" external tone="muted" data-testid="powered-by-link">{{ PRODUCT_NAME }}</UiLink>
  </p>
</template>
