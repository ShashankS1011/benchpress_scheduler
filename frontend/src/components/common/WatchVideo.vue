<script setup lang="ts">
// "Watch how": a quiet button that opens a how-to video in a dialog (UiDialog, on Reka's Dialog: focus trap, Escape,
// focus back to the button). With several videos for one screen it is a menu (UiMenu) that names each, and the chosen
// one opens. The video never autoplays and has native controls. Its captions are part of the picture, so it works
// without sound; the English captions track is there for players that want it, off by default so the words do not show
// twice. Closing the dialog removes the player, which stops it.
import { computed, ref } from 'vue'
import { UiButton, UiDialog, UiMenu } from '@/components/ui'
import type { UiMenuGroup } from '@/components/ui'
import { __ } from '@/i18n'
import { VIDEOS, videoSrc, type VideoId } from '@/lib/videos'

const props = withDefaults(defineProps<{ video?: VideoId; videos?: VideoId[]; label?: string; size?: 'sm' | 'md' }>(), {
  video: undefined,
  videos: undefined,
  label: '',
  size: 'md',
})
const list = computed<VideoId[]>(() => (props.videos?.length ? props.videos : props.video ? [props.video] : []))
const open = ref(false)
const current = ref<VideoId | null>(null)
const meta = computed(() => (current.value ? VIDEOS[current.value] : null))
const src = computed(() => (current.value ? videoSrc(current.value) : null))
const play = (id: VideoId) => {
  current.value = id
  open.value = true
}
const groups = computed<UiMenuGroup[]>(() => [
  {
    label: __('How-to videos'),
    items: list.value.map((id) => ({
      key: id,
      testid: 'watch-item-' + id,
      label: __(VIDEOS[id].title),
      icon: 'lucide-circle-play',
      onSelect: () => play(id),
    })),
  },
])
</script>

<template>
  <UiButton
    v-if="list.length === 1"
    variant="quiet"
    :size="size"
    icon="lucide-circle-play"
    :label="label || __('Watch how')"
    :aria-label="__('Watch how: {0}', [__(VIDEOS[list[0]].title)])"
    :data-testid="'watch-' + list[0]"
    @click="play(list[0])"
  />
  <UiMenu v-else-if="list.length > 1" :groups="groups" align="end" content-class="w-64" :aria-label="__('How-to videos')">
    <template #trigger>
      <UiButton variant="quiet" :size="size" icon="lucide-circle-play" icon-right="lucide-chevron-down" :label="label || __('Watch how')" data-testid="watch-menu" />
    </template>
  </UiMenu>
  <UiDialog v-model:open="open" :title="meta ? __(meta.title) : ''" :description="meta ? __(meta.description) : undefined" size="wide" :data-testid="'watch-dialog-' + (current || '')">
    <video
      v-if="open && src"
      class="aspect-video w-full rounded-control bg-sunk"
      controls
      playsinline
      preload="metadata"
      :poster="src.poster"
      :data-testid="'watch-player-' + current"
    >
      <source :src="src.mp4" type="video/mp4" />
      <track kind="captions" srclang="en" :label="__('English')" :src="src.vtt" />
    </video>
  </UiDialog>
</template>
