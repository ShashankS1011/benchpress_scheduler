// The how-to videos (video/ in the workspace makes them with Remotion; they ship as public files of the app).
// Each has its captions track and a poster next to it under /assets/benchpress_scheduler/videos/.
export type VideoId = 'create-event-type' | 'create-team' | 'round-robin' | 'how-it-works'

export const VIDEOS: Record<VideoId, { title: string; description: string }> = {
  'create-event-type': { title: 'Create an event type', description: 'Make a kind of meeting with its own booking link.' },
  'create-team': { title: 'Create a team', description: 'Invite your hosts, make a team and choose its manager.' },
  'round-robin': { title: 'Set up round robin', description: 'Share one link; each booking goes to the next free host.' },
  'how-it-works': { title: 'How it all works', description: 'From inviting your team to a customer booking a time.' },
}

const BASE = '/assets/benchpress_scheduler/videos/'
export const videoSrc = (id: VideoId) => ({ mp4: `${BASE}${id}.mp4`, vtt: `${BASE}${id}.vtt`, poster: `${BASE}${id}.jpg` })
