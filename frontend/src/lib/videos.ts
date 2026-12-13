// The how-to videos (video/ in the workspace makes them with Remotion; they ship as public files of the app).
// Each has its captions track and a poster next to it under /assets/benchpress_scheduler/videos/.
export type VideoId =
  | 'how-it-works'
  | 'dashboard'
  | 'create-event-type'
  | 'round-robin'
  | 'share-and-embed'
  | 'bookings'
  | 'availability'
  | 'create-team'
  | 'teams'
  | 'reports'
  | 'settings'

export const VIDEOS: Record<VideoId, { title: string; description: string }> = {
  'how-it-works': { title: 'How it all works', description: 'From inviting your team to a customer booking a time.' },
  dashboard: { title: 'Your dashboard', description: 'What each part of the dashboard tells you.' },
  'create-event-type': { title: 'Event types, step by step', description: 'Every part of an event type: who it is for, the kinds, hours, location and questions.' },
  'round-robin': { title: 'Set up round robin', description: 'Share one link; each booking goes to the next free host.' },
  'share-and-embed': { title: 'Share and embed', description: 'The booking link, and the inline, pop-up and floating embeds for your website.' },
  bookings: { title: 'Bookings', description: 'The tabs, filters and everything in a booking.' },
  availability: { title: 'Availability', description: 'Weekly hours, time zone, date overrides and several schedules.' },
  'create-team': { title: 'Create a team', description: 'Invite your hosts, make a team and choose its manager.' },
  teams: { title: 'Teams', description: 'What a team is and how its bookings are shared.' },
  reports: { title: 'Reports', description: 'The figures, charts and export.' },
  settings: { title: 'Settings and the app', description: 'Your profile, the workspace settings, and installing the app.' },
}

const BASE = '/assets/benchpress_scheduler/videos/'
export const videoSrc = (id: VideoId) => ({ mp4: `${BASE}${id}.mp4`, vtt: `${BASE}${id}.vtt`, poster: `${BASE}${id}.jpg` })
