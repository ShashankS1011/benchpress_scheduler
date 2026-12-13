// A new team event type starts with all the team's members as hosts (owner request, 13 Dec 2026): the manager does
// not add again the people the admin already put in the team; the Team tab is for exceptions.
import { describe, expect, it } from 'vitest'
import { teamHostsFor, type EventHostRow } from '../model'

const team = [
  { name: 'H1', display_name: 'Tom Becker', photo: '/files/tom.png' },
  { name: 'H2', display_name: 'Priya Nair' },
  { name: 'H3', display_name: 'Lena Hoffmann' },
]

describe('team hosts of a new event type', () => {
  it('starts with every member, in the team order, rotating', () => {
    expect(teamHostsFor([], team, 'Round robin')).toEqual([
      { host: 'H1', display_name: 'Tom Becker', role: 'Rotating', photo: '/files/tom.png' },
      { host: 'H2', display_name: 'Priya Nair', role: 'Rotating' },
      { host: 'H3', display_name: 'Lena Hoffmann', role: 'Rotating' },
    ])
  })
  it('a collective meeting includes everyone', () => {
    expect(teamHostsFor([], team, 'Collective')!.map((h) => h.role)).toEqual(['Fixed', 'Fixed', 'Fixed'])
  })
  it("keeps the manager's own choice of this team's members", () => {
    const chosen: EventHostRow[] = [{ host: 'H2', display_name: 'Priya Nair', role: 'Fixed' }]
    expect(teamHostsFor(chosen, team, 'Round robin')).toBeNull()
  })
  it('replaces hosts of another team after a change of owner', () => {
    const other: EventHostRow[] = [{ host: 'X9', display_name: 'Someone else', role: 'Rotating' }]
    expect(teamHostsFor(other, team, 'Round robin')!.map((h) => h.host)).toEqual(['H1', 'H2', 'H3'])
  })
  it('a team with no active members gives nothing to fill', () => {
    expect(teamHostsFor([], [], 'Round robin')).toBeNull()
  })
})
