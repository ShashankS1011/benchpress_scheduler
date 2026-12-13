# How-to videos

Four short walkthroughs of the real app, with a narrator and captions. They play inside the app too: every **Watch how** button opens the one that fits the screen (Event types and the event type editor, Teams, and **How it works** on the Dashboard).

| Video | What it shows | Length |
|---|---|---|
| [Create an event type](../benchpress_scheduler/public/videos/create-event-type.mp4) | A host makes a one-on-one meeting with its own booking link: title, duration, hours, location, questions, then the link to share or embed. | 1:10 |
| [Create a team](../benchpress_scheduler/public/videos/create-team.mp4) | An admin invites the hosts, makes a team, adds the members and picks the manager. | 0:58 |
| [Set up round robin](../benchpress_scheduler/public/videos/round-robin.mp4) | The team manager turns the Sales demo template into a round robin event type, adds the hosts and chooses how a host is picked. | 1:08 |
| [How it all works](../benchpress_scheduler/public/videos/how-it-works.mp4) | The whole path: inviting the team, each host's Get ready list and Google Calendar, a customer booking on the team link, the confirmation email, and the booking landing with the next free host. | 1:18 |

Each video has an English captions file next to it (`.vtt`, the same folder) and a poster image (`.jpg`).

## Do all hosts need the Google Cloud console?

No. A System Manager creates one Google client in the Google Cloud console **once for the site** and saves its keys in Settings › Calendars and apps. Each host then only presses **Connect Google Calendar** on their own card. See [Integrations](INTEGRATIONS.md).

## How they are made

The videos are rendered with [Remotion](https://www.remotion.dev/) from screenshots of the demo site taken by a browser script while it does each task for real (so every screen in a video is a screen of this version of the app). The narration is recorded line by line with a local text-to-speech voice, and the captions use the same timing. The demo data is invented ([Demo data](DEMO-DATA.md)).

When a screen in a video changes, the videos are captured and rendered again from that script; the captions and the poster are regenerated with them.
