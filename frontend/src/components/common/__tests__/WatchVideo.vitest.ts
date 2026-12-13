// @vitest-environment jsdom
// "Watch how": the button opens the video in a dialog, never autoplays, has its captions in the picture (the track
// stays off) and a poster; a team event type shows the round robin video.
import { describe, expect, it } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import WatchVideo from '../WatchVideo.vue'
import type { VideoId } from '@/lib/videos'

const show = (props: { video?: VideoId; videos?: VideoId[]; label?: string }) =>
  mount(WatchVideo, { props, attachTo: document.body, global: { mocks: { __: (s: string, a?: string[]) => (a || []).reduce((t, v, i) => t.replace(`{${i}}`, v), s) } } })

describe('Watch how', () => {
  it('opens the video with captions on, a poster and no autoplay', async () => {
    const w = show({ video: 'create-team' })
    const button = w.get('[data-testid=watch-create-team]')
    expect(button.attributes('aria-label')).toBe('Watch how: Create a team')
    expect(document.querySelector('video')).toBeNull()
    await button.trigger('click')
    await flushPromises()
    const video = document.querySelector('[data-testid=watch-player-create-team]') as HTMLVideoElement
    expect(video).not.toBeNull()
    expect(video.hasAttribute('autoplay')).toBe(false)
    expect(video.hasAttribute('controls')).toBe(true)
    expect(video.getAttribute('poster')).toBe('/assets/benchpress_scheduler/videos/create-team.jpg')
    expect(video.querySelector('source')!.getAttribute('src')).toBe('/assets/benchpress_scheduler/videos/create-team.mp4')
    const track = video.querySelector('track')!
    // The captions are in the picture: the track is there but off, so the words never show twice.
    expect([track.getAttribute('kind'), track.getAttribute('srclang'), track.hasAttribute('default')]).toEqual(['captions', 'en', false])
    expect(document.body.textContent).toContain('Create a team')
    w.unmount()
  })

  it('several videos: a menu names each, and the chosen one opens', async () => {
    const w = show({ videos: ['teams', 'create-team', 'round-robin'] })
    const trigger = w.get('[data-testid=watch-menu]')
    trigger.element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await flushPromises()
    const items = [...document.querySelectorAll('[data-testid^=watch-item-]')].map((e) => e.textContent?.trim())
    expect(items).toEqual(['Teams', 'Create a team', 'Set up round robin'])
    ;(document.querySelector('[data-testid=watch-item-create-team]') as HTMLElement).click()
    await flushPromises()
    expect(document.querySelector('[data-testid=watch-player-create-team] source')!.getAttribute('src')).toBe('/assets/benchpress_scheduler/videos/create-team.mp4')
    w.unmount()
  })
})
