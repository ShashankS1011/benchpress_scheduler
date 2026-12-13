<script setup lang="ts">
// "Watch how": a quiet button that opens a how-to video in a dialog (UiDialog, on Reka's Dialog: focus trap, Escape,
// focus back to the button). The video never autoplays and has native controls. Its captions are part of the picture,
// so it works without sound; the English captions track is there for players that want it, off by default so the words
// do not show twice. Closing the dialog removes the player, which stops it.
import { computed, ref } from 'vue'
import { UiButton, UiDialog } from '@/components/ui'
import { __ } from '@/i18n'
import { VIDEOS, videoSrc, type VideoId } from '@/lib/videos'

const props = withDefaults(defineProps<{ video: VideoId; label?: string; size?: 'sm' | 'md' }>(), { label: '', size: 'md' })
const open = ref(false)
const meta = computed(() => VIDEOS[props.video])
const src = computed(() => videoSrc(props.video))
</script>

<template>
  <UiButton
    variant="quiet"
    :size="size"
    icon="lucide-circle-play"
    :label="label || __('Watch how')"
    :aria-label="__('Watch how: {0}', [__(meta.title)])"
    :data-testid="'watch-' + video"
    @click="open = true"
  />
  <UiDialog v-model:open="open" :title="__(meta.title)" :description="__(meta.description)" size="wide" :data-testid="'watch-dialog-' + video">
    <video
      v-if="open"
      class="aspect-video w-full rounded-control bg-black"
      controls
      playsinline
      preload="metadata"
      :poster="src.poster"
      :data-testid="'watch-player-' + video"
    >
      <source :src="src.mp4" type="video/mp4" />
      <track kind="captions" srclang="en" :label="__('English')" :src="src.vtt" />
    </video>
  </UiDialog>
</template>
