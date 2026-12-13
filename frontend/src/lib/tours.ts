// Product tours (owner, 11 Dec 2026): "Getting started" walks a person through the app, one coach mark per step
// (UiCoachMark), pointing at the real part of the screen. Two tours: the host tour (make an event type from a
// template, share it, set hours, handle bookings, profile and calendar) and the admin tour (the set-up checklist,
// Settings: Branding, People, workspace defaults, Calendars and apps, Assignment rules; Teams; Reports). The runner is
// components/tour/TourRunner.vue; progress is stores/tour.ts.
//
// A step:
//   at       where it shows: `path` (+ `settings` for a Settings section). With `match`, any address matching it is
//            good enough (the event type editor at /event-types/new or /event-types/<name>). No `at`: wherever the
//            person is.
//   target   CSS selectors of the element to point at, first visible wins (a sidebar link, else the menu button on
//            a phone). No target: the note sits near the top centre.
//   side     which side of the element the note sits on; align where along that side (start, center, end).
//   optional the target may be missing (no team yet, the checklist already folded away): skip the step then.
//   advance  a step that asks the person to do something moves on by itself when the address matches `route` or
//            `selector` shows. Next always works too.
// Words follow ux spec 44: plain, short, second person, no exclamation marks, no product names other than
// Benchpress Scheduler, Google and Jitsi.
import type { SettingsKey } from './settings'

export type TourId = 'host' | 'admin'

export interface TourStep {
  id: string
  title: string
  body: string
  hint?: string
  at?: { path: string; settings?: SettingsKey; match?: RegExp }
  target?: string[]
  side?: 'top' | 'right' | 'bottom' | 'left'
  /** Where along that side the note lines up with the element (center when unset). */
  align?: 'start' | 'center' | 'end'
  optional?: boolean
  advance?: { route?: RegExp; selector?: string }
}

export interface Tour {
  id: TourId
  label: string
  /** One line under the label in Getting started. */
  blurb: string
  steps: TourStep[]
}

const id = (t: string) => `[data-testid="${t}"]`
const nav = (t: string) => [`${id('sidebar')} ${id('nav-' + t)}`, id('sidebar-toggle')]
const START = id('getting-started')

export const TOURS: Record<TourId, Tour> = {
  host: {
    id: 'host',
    label: 'Host tour',
    blurb: 'Make an event type, share it, set your hours and handle bookings.',
    steps: [
      {
        id: 'welcome',
        at: { path: '/' },
        title: 'Welcome to Benchpress Scheduler',
        body: 'This tour shows how people book time with you: your event types, your hours, your link and your bookings. It takes about three minutes. End it at any time and continue later from Getting started.',
      },
      {
        id: 'nav-event-types',
        at: { path: '/' },
        target: nav('event-types'),
        side: 'right',
        title: 'Event types',
        body: 'An event type is a meeting people can book, such as a 30-minute intro call. Each one has its own booking link.',
      },
      {
        id: 'new-event-type',
        at: { path: '/event-types' },
        target: [id('new-event-type'), id('et-empty-create')],
        title: 'Create your first event type',
        body: 'Choose New event type, then pick a template. A template fills in the length and the questions; you can change all of it.',
        hint: 'Do it now, or choose Next to look around first.',
        advance: { route: /^\/event-types\/new/ },
      },
      {
        id: 'name',
        at: { path: '/event-types/new', match: /^\/event-types\/(?!$).+/ },
        target: [id('f-title')],
        title: 'Name it',
        body: 'Invitees see this name on your booking page and in their emails. The link is made from it; you can change the link under Share.',
      },
      {
        id: 'location',
        at: { path: '/event-types/new', match: /^\/event-types\/(?!$).+/ },
        // The Location tab itself (Reka names a tab trigger <base>-trigger-<value>), not its hidden panel.
        target: ['[role="tab"][id$="-trigger-location"]'],
        title: 'Where you meet',
        body: 'Under Location: Jitsi video works with no set-up. For Google Meet, add your Google calendar first, under Calendars and apps in Settings. In person, phone and your own video link are there too.',
      },
      {
        id: 'save',
        at: { path: '/event-types/new', match: /^\/event-types\/(?!$).+/ },
        target: [id('save')],
        side: 'top',
        title: 'Save it',
        body: 'Save creates the event type and turns it on. People can book it straight away.',
        hint: 'Choose Save now, or Next to skip.',
        advance: { selector: id('share-panel') },
      },
      {
        id: 'share',
        target: [id('share-panel')],
        optional: true,
        title: 'Share your link',
        body: 'Copy the link into an email or your signature, or open Preview to see the page as an invitee does. Share also has the code to put the booking page on a website.',
      },
      {
        id: 'availability',
        at: { path: '/availability' },
        target: [id('weekly-panel')],
        title: 'Your weekly hours',
        body: 'People can book only inside these hours. When you are away on a day, add it under date overrides; that day then shows no times.',
      },
      {
        id: 'bookings',
        at: { path: '/bookings' },
        target: [id('booking-filters'), id('bookings-empty')],
        title: 'Your bookings',
        body: 'Every booking lands here. Open one to see the invitee’s answers, reschedule it or cancel it; the invitee gets an email each time. Requests that need your yes wait under Pending.',
      },
      {
        id: 'profile',
        at: { path: '/' },
        target: [id('user-menu')],
        side: 'bottom',
        title: 'Your profile and calendar',
        body: 'Settings, in this menu, holds your name, photo and time zone. Under Calendars and apps, connect Google so busy times there are blocked and new bookings are added to your calendar.',
      },
      {
        id: 'done',
        at: { path: '/' },
        target: [START],
        side: 'right',
        optional: false,
        title: 'That is the tour',
        body: 'Take it again from Getting started at any time. Next: open your booking page from Share and book a test meeting with yourself.',
      },
    ],
  },
  admin: {
    id: 'admin',
    label: 'Admin tour',
    blurb: 'Set up the workspace: brand, people, defaults and integrations.',
    steps: [
      {
        id: 'welcome',
        at: { path: '/' },
        title: 'Set up your workspace',
        body: 'As the admin you set the workspace up once: its brand, its people and its defaults. Then each host does their own part. This tour shows where each step lives.',
      },
      {
        id: 'checklist',
        at: { path: '/' },
        target: [id('setup-checklist'), id('setup-ready')],
        optional: true,
        title: 'Your set-up checklist',
        body: 'The dashboard lists the set-up steps in order and ticks each one off. Until the required ones are done, hosts see “Waiting for your admin” with what is missing.',
      },
      {
        id: 'settings',
        at: { path: '/' },
        target: [id('user-menu')],
        title: 'Settings',
        body: 'Everything you set for the workspace is in Settings, in this menu: branding, people, assignment rules, workspace defaults and integrations. The next steps open it for you.',
      },
      {
        id: 'branding',
        at: { path: '/', settings: 'branding' },
        target: [`${id('settings-pane')} h1`],
        side: 'bottom',
        title: 'Branding',
        body: 'Your organisation’s name, logo and colour. Booking pages, emails and this app use them. The preview beside the form shows a booking page as you type.',
      },
      {
        id: 'people',
        at: { path: '/', settings: 'people' },
        target: [id('invite-open'), id('people-empty-invite')],
        side: 'left',
        title: 'Invite your hosts',
        body: 'Invite each person who takes bookings. They get an email to set a password, then they see their own Get ready steps on the dashboard.',
      },
      {
        id: 'workspace',
        at: { path: '/', settings: 'workspace' },
        target: [`${id('settings-pane')} h1`],
        side: 'bottom',
        title: 'Workspace defaults',
        body: 'The time zone, week start and limits every new event type starts from, the consent text invitees see, and the websites allowed to show your booking pages.',
      },
      {
        id: 'integrations',
        at: { path: '/', settings: 'integrations' },
        target: [id('workspace-cards'), id('own-cards')],
        side: 'top',
        title: 'Calendars and apps',
        body: 'Google keys let hosts connect their calendars; a System Manager adds them. Jitsi video works with no set-up. Webhooks send each booking to your other systems.',
      },
      {
        // Assignment rules spec 44-ux §7 (A-08): between Calendars and apps and Teams.
        id: 'assignment-rules',
        at: { path: '/', settings: 'assignment-rules' },
        // Under the list, so the rules and New rule stay in view (53-design-review-r2 §7): the "When no rule fits"
        // line shows only once the list has loaded. An empty list points at its own New rule, a workspace without
        // round robin types at Open Teams. No h1 fallback: the runner takes the first selector that matches, and
        // the h1 shows before the list has loaded.
        target: [id('rules-how'), id('rules-empty-new'), id('rules-no-rr-teams')],
        side: 'bottom',
        align: 'start',
        title: 'Assignment rules',
        body: 'Send round robin bookings to the right hosts: by the invitee’s answer, such as which product they ask about, or by the day of the meeting. When no rule fits, the event type picks from its own hosts, by its own method.',
      },
      {
        id: 'teams',
        at: { path: '/teams' },
        target: [id('team-new'), id('teams-empty-new'), id('teams-list')],
        optional: true,
        title: 'Teams',
        body: 'A team lets invitees book whoever is free (round robin) or everyone at once (collective). Create a team, add hosts, then make a team event type.',
      },
      {
        id: 'reports',
        at: { path: '/reports' },
        target: [id('report-filters')],
        title: 'Reports',
        body: 'Bookings over time, the busiest hours, and who and what gets booked. Export any view as a CSV file.',
      },
      {
        id: 'done',
        at: { path: '/' },
        target: [START],
        side: 'right',
        title: 'You are set',
        body: 'Finish the checklist on the dashboard. To see what your hosts do, take the host tour from Getting started.',
      },
    ],
  },
}
