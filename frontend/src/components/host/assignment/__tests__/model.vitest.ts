// A-05: the rule form's model (44-ux.md §2.2): what the chosen event types offer, the checks with the server's words,
// and the save body.
import { describe, expect, it } from 'vitest'
import {
  SEVERAL,
  errorKeysInOrder,
  formFromRule,
  groupRules,
  hostChoices,
  liveErrors,
  payload,
  sharedQuestions,
  snapshot,
  teamOfTypes,
  teamsOf,
  typesOfTeam,
  validate,
  type RuleOptions,
  type RuleRow,
} from '../model'

const product = { key: 'product', label: 'Which product is this about?', type: 'dropdown', options: ['Hardware', 'Software', 'Billing'] }
const notes = { key: 'notes', label: 'Notes', type: 'short text', options: [] }
const OPTS: RuleOptions = {
  time_zone: 'Asia/Kolkata',
  event_types: [
    { name: 'ET1', title: 'Support call', team_title: 'Demo Sales', is_active: 1, questions: [product, notes], hosts: [{ host: 'H1', display_name: 'One' }, { host: 'H2', display_name: 'Two' }] },
    { name: 'ET2', title: 'Sales call', team_title: 'Demo Sales', is_active: 1, questions: [notes], hosts: [{ host: 'H2', display_name: 'Two' }, { host: 'H3', display_name: 'Three' }] },
  ],
}
const form = (over: Record<string, unknown> = {}) => ({ ...formFromRule(null), ...over })

describe('assignment rule model', () => {
  it('offers the questions on every checked event type, by label', () => {
    expect(sharedQuestions(OPTS, form({ event_types: [] }))).toEqual([])
    expect(sharedQuestions(OPTS, form({ event_types: ['ET1'] })).map((q) => q.key)).toEqual(['notes', 'product'])
    expect(sharedQuestions(OPTS, form({ event_types: ['ET1', 'ET2'] })).map((q) => q.key)).toEqual(['notes'])
  })

  it('offers the rotating hosts of the checked event types, each once', () => {
    expect(hostChoices(OPTS, form({ event_types: ['ET1'] })).map((h) => h.host)).toEqual(['H1', 'H2'])
    expect(hostChoices(OPTS, form({ event_types: ['ET1', 'ET2'] })).map((h) => h.host)).toEqual(['H1', 'H2', 'H3'])
  })

  it('validates on save with the server words', () => {
    const e = validate(OPTS, form({ priority: null }))
    expect(e).toEqual({
      title: 'Give the rule a name.',
      event_types: 'Choose at least one event type.',
      hosts: 'Add at least one host.',
      priority: 'Enter a whole number from 0 to 999.',
    })
    expect(validate(OPTS, form({ priority: 1000 })).priority).toBe('Enter a whole number from 0 to 999.')
    expect(validate(OPTS, form({ priority: 2.5 })).priority).toBe('Enter a whole number from 0 to 999.')
    const choice = validate(OPTS, form({ title: 'x', event_types: ['ET1'], question_key: 'product', hosts: [{ host: 'H1', display_name: 'One' }] }))
    expect(choice).toEqual({ answer_values: 'Choose at least one answer.' })
    const text = validate(OPTS, form({ title: 'x', event_types: ['ET1'], question_key: 'notes', answers_text: ' \n ', hosts: [{ host: 'H1', display_name: 'One' }] }))
    expect(text).toEqual({ answer_values: 'Enter at least one answer.' })
  })

  it('shows at once what a change of event types breaks, and drops nothing', () => {
    const f = form({ event_types: ['ET2'], question_key: 'product', answer_values: ['Hardware'], hosts: [{ host: 'H1', display_name: 'One' }, { host: 'H3', display_name: 'Three' }] })
    const live = liveErrors(OPTS, f)
    expect(live.question_key).toBe('This question is not on every chosen event type.')
    expect(live['hosts.0']).toBe('One is not a rotating host on the chosen event types. Remove them, or choose an event type they rotate on.')
    expect(live['hosts.1']).toBeUndefined()
    expect(f.answer_values).toEqual(['Hardware'])
    // A checked event type the options no longer list (no longer round robin): nothing red on open, the server's words
    // only on Save (Option C review 4).
    const rule = { event_types: [{ name: 'ET9', title: 'Old call' }] } as unknown as RuleRow
    expect(liveErrors(OPTS, form({ event_types: ['ET9'] })).event_types).toBeUndefined()
    expect(validate(OPTS, form({ event_types: ['ET9'] }), rule).event_types).toBe('Old call is not a round robin event type any more. Remove it.')
  })

  it('orders error keys like the fields', () => {
    expect(errorKeysInOrder({ priority: 'p', 'hosts.1': 'b', title: 't', hosts: 'h', 'hosts.0': 'a', event_types: 'e' })).toEqual([
      'title',
      'event_types',
      'hosts',
      'hosts.0',
      'hosts.1',
      'priority',
    ])
  })

  it('builds the record: child rows, answers by question type one per line, days Monday first, hosts in order', () => {
    const f = form({
      name: 'R1',
      title: ' Hardware questions ',
      priority: 10,
      event_types: ['ET1'],
      question_key: 'product',
      answer_values: ['Hardware'],
      days: ['Sunday', 'Monday'],
      hosts: [{ host: 'H2', display_name: 'Two' }, { host: 'H1', display_name: 'One' }],
    })
    expect(payload(OPTS, f)).toEqual({
      title: 'Hardware questions',
      rule: 'Round Robin',
      priority: 10,
      event_types: [{ event_type: 'ET1' }],
      question_key: 'product',
      answer_values: 'Hardware',
      days: [{ day: 'Monday' }, { day: 'Sunday' }],
      hosts: [{ host: 'H2' }, { host: 'H1' }],
    })
    const t = form({ event_types: ['ET1'], question_key: 'notes', answers_text: 'VIP\n vip \nPress\n' })
    expect(payload(OPTS, t).answer_values).toBe('VIP\nPress')
  })

  it('reads a saved rule back into the form and tells changes', () => {
    const row = {
      name: 'R1', title: 'T', enabled: 1, priority: 3, rule: 'Load Balancing', event_types: [{ name: 'ET1', title: 'Support call' }],
      question_key: 'notes', question_label: 'Notes', question_type: 'short text', answer_values: ['a', 'b'], days: ['Friday'],
      hosts: [{ host: 'H1', display_name: 'One' }], last_host: '', last_host_name: '',
    } as RuleRow
    const f = formFromRule(row)
    expect(f.rule).toBe('Load Balancing')
    expect(formFromRule({ ...row, hosts: [{ host: 'H1', display_name: 'One', photo: '/files/one.png' }] }).hosts).toEqual([
      { host: 'H1', display_name: 'One', photo: '/files/one.png' },
    ])
    expect(f.answers_text).toBe('a\nb')
    expect(f.answer_values).toEqual([])
    const before = snapshot(f)
    f.hosts = [...f.hosts, { host: 'H2', display_name: 'Two' }]
    expect(snapshot(f)).not.toBe(before)
  })

  describe('teams (Option C: team first)', () => {
    const T: RuleOptions = {
      event_types: [
        { name: 'PD', title: 'Product demo', team: 'S', team_title: 'Sales', questions: [], hosts: [] },
        { name: 'SC', title: 'Support call', team: 'S', team_title: 'Sales', questions: [], hosts: [] },
        { name: 'ON', title: 'Onboarding call', team: 'U', team_title: 'Support', questions: [], hosts: [] },
      ],
    }
    const row = (name: string, types: string[]) =>
      ({ name, title: name, enabled: 1, priority: 0, rule: 'Round Robin', event_types: types.map((n) => ({ name: n, title: n })) }) as unknown as RuleRow

    it('lists the teams with round robin event types, by title, and the types of a Team value', () => {
      expect(teamsOf(T).map((t) => [t.title, t.types.map((e) => e.name)])).toEqual([
        ['Sales', ['PD', 'SC']],
        ['Support', ['ON']],
      ])
      expect(typesOfTeam(T, 'U').map((e) => e.name)).toEqual(['ON'])
      expect(typesOfTeam(T, SEVERAL).map((e) => e.name)).toEqual(['PD', 'SC', 'ON'])
      expect(teamsOf(null)).toEqual([])
    })

    it('reads the Team value of a saved rule from its event types', () => {
      expect(teamOfTypes(T, ['SC'])).toBe('S')
      expect(teamOfTypes(T, ['PD', 'SC'])).toBe('S')
      expect(teamOfTypes(T, ['SC', 'ON'])).toBe(SEVERAL)
      // A type that is no longer round robin is not counted; none known gives null.
      expect(teamOfTypes(T, ['GONE', 'ON'])).toBe('U')
      expect(teamOfTypes(T, ['GONE'])).toBeNull()
    })

    it('groups the list by team, then Several teams, then Not in use; a team without a rule has no group', () => {
      const g = groupRules([row('A', ['PD']), row('B', ['ON', 'SC']), row('C', ['SC']), row('D', ['GONE'])], T)
      expect(g.map((x) => [x.kind, x.title, x.rules.map((r) => r.name)])).toEqual([
        ['team', 'Sales', ['A', 'C']],
        ['several', 'Several teams', ['B']],
        ['unused', 'Not in use', ['D']],
      ])
      expect(g[0].types).toEqual(['Product demo', 'Support call'])
      // Without the options the list is one group.
      expect(groupRules([row('A', ['PD'])], null).map((x) => x.kind)).toEqual(['all'])
      expect(groupRules([], T)).toEqual([])
    })
  })
})
