# How-to videos

Eleven short walkthroughs of the real app, one for every section, with a narrator, captions and live typing. They play inside the app too: every section has a **Watch how** button that opens the right one (a small menu where a section has several).

| Video | What it shows | Length | In the app |
|---|---|---|---|
| [How it all works](../benchpress_scheduler/public/videos/how-it-works.mp4) | The whole path: inviting the team, each host's Get ready list and Google Calendar, a customer booking on the team link, the confirmation email, and the booking landing with the next free host. | 1:20 | Dashboard |
| [Your dashboard](../benchpress_scheduler/public/videos/dashboard.mp4) | Meetings held, Next bookings, Get ready, Your links, the guided tour, and what admins see. | 1:06 | Dashboard |
| [Event types, step by step](../benchpress_scheduler/public/videos/create-event-type.mp4) | What an event type is; Me or a team; the four kinds (one-on-one, group, round robin, collective); title, link name, duration, description, colour, confirmation; schedules, notice, booking window, buffers and limits; location; questions. | 2:40 | Event types, editor |
| [Set up round robin](../benchpress_scheduler/public/videos/round-robin.mp4) | The Sales demo template as a round robin: the whole team becomes its hosts, then how a host is picked (Round robin or Load balancing). | 1:08 | Event types, editor, Teams |
| [Share and embed](../benchpress_scheduler/public/videos/share-and-embed.mp4) | The booking link, Preview, and the three website snippets: inline, pop-up button and floating button, shown on a sample company website; Allowed websites. | 1:20 | Event types, editor |
| [Bookings](../benchpress_scheduler/public/videos/bookings.mp4) | Upcoming, Pending, Past and Cancelled; filters and search; the booking sheet (answers, integrations, history); reschedule, cancel, accept and decline. | 1:14 | Bookings |
| [Availability](../benchpress_scheduler/public/videos/availability.mp4) | Schedules, time zone, weekly hours, split days and copying hours, date overrides, a second schedule (weekend support), and choosing a schedule per event type. | 1:23 | Availability |
| [Create a team](../benchpress_scheduler/public/videos/create-team.mp4) | An admin invites the hosts, makes a team, adds the members and picks the manager. | 0:58 | Teams |
| [Teams](../benchpress_scheduler/public/videos/teams.mp4) | What a team (such as a sales team) is, members and managers, and how its bookings are shared. | 0:42 | Teams |
| [Reports](../benchpress_scheduler/public/videos/reports.mp4) | Period and filters, the figures, bookings over time, busiest times, by event type, and Export CSV. | 0:45 | Reports |
| [Settings and the app](../benchpress_scheduler/public/videos/settings.mp4) | The user menu, theme and **Install app**; Profile and calendars; for admins: Workspace, Branding, Email, People, Assignment rules, Calendars and apps, Activity log. | 1:20 | Settings |

Each video has an English captions file next to it (`.vtt`, the same folder) and a poster image (`.jpg`).

## Do all hosts need the Google Cloud console?

No. A System Manager creates one Google client in the Google Cloud console **once for the site** and saves its keys in Settings › Calendars and apps. Each host then only presses **Connect Google Calendar** on their own card. See [Integrations](INTEGRATIONS.md).

## How they are made

The videos are rendered with [Remotion](https://www.remotion.dev/) from screenshots of the demo site taken by a browser script while it does each task for real (so every screen in a video is a screen of this version of the app); typing is drawn letter by letter into the real field. The narration is recorded line by line with a local text-to-speech voice, and the captions use the same timing. The demo data is invented ([Demo data](DEMO-DATA.md)).

When a screen in a video changes, the videos are captured and rendered again from that script; the captions and the poster are regenerated with them.
