// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { reactive } from 'vue'
import { assignedByText, blankForm, type Kind, embedPath, fieldLabel, fieldTestid, fromServer, methodLabel, previewPath, questionKey, serverFieldErrors, slugify, tabOf, toPayload, validate, withoutOwner } from '../model'
import { eventTemplates } from '@/lib/templates'
import QuestionEditor from '../QuestionEditor.vue'
import LocationTab from '../LocationTab.vue'
import ColorSwatches from '../ColorSwatches.vue'
import ShareTab from '../ShareTab.vue'
import TeamTab from '../TeamTab.vue'
import { session } from '@/stores/session'

const tick = () => new Promise((r) => setTimeout(r, 30))

describe('model', () => {
  it('slugify and question keys', () => {
    expect(slugify('Sales demo (30 min)!')).toBe('sales-demo-30-min')
    expect(questionKey('Company name', [])).toBe('company_name')
    expect(questionKey('Company name', ['company_name'])).toBe('company_name_2')
    expect(questionKey('Email', [])).toBe('q_email')
  })
  it('maps stub field names and drops nothing the editor needs', () => {
    const f = fromServer({ name: 'ET-1', title: 'A', slug: 'a-b', buffer_after_minutes: 10, minimum_notice_minutes: 240, max_days_ahead: 60, daily_limit: 3, location_text: 'x', questions: [{ key: 'k', label: 'K', type: 'Text', required: 1 }], color: '#e2751a' })
    expect(f.buffer_after_min).toBe(10)
    expect(f.min_notice_minutes).toBe(240)
    expect(f.window_days).toBe(60)
    expect(f.max_per_day).toBe(3)
    expect(f.location_value).toBe('x')
    expect(f.questions[0]).toMatchObject({ type: 'short text', required: true })
    expect(f.color).toBe('#E2751A')
  })
  it('payload has 0/1 flags, no display fields, hosts only for team types', () => {
    const f = { ...blankForm(), title: ' T ', slug: 'tt-x', hosts: [{ host: 'H1', display_name: 'Ana', role: 'Rotating' as const }] }
    const p = toPayload(f)
    expect(p.title).toBe('T')
    expect(p.is_active).toBe(1)
    expect(p.hosts).toEqual([])
    expect(p.name).toBeUndefined()
    const t = toPayload({ ...f, owner_kind: 'Team', team: 'TM1', name: 'ET-1' })
    // Priority and weight are no longer sent (assignment rules, owner decision D-2): host and role only, in turn order.
    expect(t.hosts).toEqual([{ host: 'H1', role: 'Rotating' }])
    expect(t.team).toBe('TM1')
    expect(t.name).toBe('ET-1')
  })
  it('validates and maps errors to tabs', () => {
    const f = { ...blankForm(), title: '', slug: 'A', color: 'blue', location_type: 'Custom link' as const, buffer_after_min: 500 }
    const e = validate(f)
    expect(Object.keys(e)).toEqual(expect.arrayContaining(['title', 'slug', 'color', 'location_value', 'buffer_after_min']))
    expect(tabOf('buffer_after_min')).toBe('limits')
    expect(tabOf('location_value')).toBe('location')
    expect(tabOf('questions.0.label')).toBe('questions')
    expect(tabOf('hosts')).toBe('team')
    expect(tabOf('slug')).toBe('details')
    expect(validate({ ...blankForm(), title: 'Ok', slug: 'ok-one' })).toEqual({})
  })
  it('choice questions need a choice; round robin needs a host', () => {
    const f = { ...blankForm(), title: 'Ok', slug: 'ok-one', owner_kind: 'Team' as const, team: 'T', kind: 'Round robin' as const, questions: [{ key: 'q', label: 'Q', type: 'radio' as const, required: false, options: '' }] }
    const e = validate(f)
    expect(e['questions.0.options']).toBeTruthy()
    expect(e.hosts).toBeTruthy()
  })
  it('server INVALID maps every named field', () => {
    expect(serverFieldErrors({ messages: ['That link name is taken.'], data: { fields: ['slug'] } })).toEqual({ slug: 'That link name is taken.' })
    expect(serverFieldErrors({ message: 'You already have an event type with this slug.' })).toEqual({ slug: 'You already have an event type with this slug.' })
    expect(serverFieldErrors({ message: 'Nope' })).toEqual({})
    // the controller's map: each field with its own message
    expect(serverFieldErrors({ messages: ['Title is required.'], data: { fields: { title: 'Title is required.', slug: 'This link is already used by another event type.' } } })).toEqual({
      title: 'Title is required.',
      slug: 'This link is already used by another event type.',
    })
    expect(withoutOwner({ name: 'ET-1', owner_kind: 'Team', team: 'TM1', host: 'H1', title: 'T' })).toEqual({ title: 'T' })
  })
  it('assignment method: read, sent, checked, and mapped to the Team tab', () => {
    expect(blankForm().assignment_method).toBe('Round Robin')
    expect(fromServer({ assignment_method: 'Load Balancing' }).assignment_method).toBe('Load Balancing')
    expect(fromServer({ assignment_method: 'Fair share' }).assignment_method).toBe('Round Robin')
    expect(fromServer({}).assignment_method).toBe('Round Robin')
    const f = fromServer({ name: 'ET-1', title: 'Support call', slug: 'support-call', team: 'TM1', kind: 'Round robin', assignment_method: 'Load Balancing', hosts: [{ host: 'H2', display_name: 'Two', role: 'Rotating', priority: 'High', weight: 300 }] })
    expect(f.hosts).toEqual([{ host: 'H2', display_name: 'Two', role: 'Rotating' }])
    expect(toPayload(f).assignment_method).toBe('Load Balancing')
    expect(toPayload(f).hosts).toEqual([{ host: 'H2', role: 'Rotating' }])
    // DR1-08: a host's photo is kept for the list and never sent back
    const p = fromServer({ kind: 'Round robin', hosts: [{ host: 'H2', display_name: 'Two', role: 'Rotating', photo: '/files/two.png' }] })
    expect(p.hosts).toEqual([{ host: 'H2', display_name: 'Two', role: 'Rotating', photo: '/files/two.png' }])
    expect(toPayload({ ...p, owner_kind: 'Team', team: 'TM1' }).hosts).toEqual([{ host: 'H2', role: 'Rotating' }])
    expect(validate({ ...f, assignment_method: 'Other' as any }).assignment_method).toBe('Choose how the host is picked.')
    expect(validate(f)).toEqual({})
    expect(tabOf('assignment_method')).toBe('team')
    expect(fieldLabel('assignment_method')).toBe('How the host is picked')
    expect(fieldTestid('assignment_method')).toBe('f-assignment-method')
    expect(serverFieldErrors({ messages: ['Choose how the host is picked.'], data: { fields: ['assignment_method'] } })).toEqual({ assignment_method: 'Choose how the host is picked.' })
    expect(fieldLabel('hosts.1.role')).toBe('Host 2')
    expect(fieldTestid('hosts.1.role')).toBe('host-remove-1')
  })
  it('method labels and the booking sheet "Assigned by" words (44-ux §0.1, §6)', () => {
    expect(methodLabel('Round Robin')).toBe('Round robin')
    expect(methodLabel('Load Balancing')).toBe('Load balancing')
    expect(assignedByText({ rule: 'Hardware questions' })).toBe('Rule: Hardware questions')
    expect(assignedByText({ method: 'Round Robin' })).toBe('Round robin')
    expect(assignedByText({ method: 'Load Balancing' })).toBe('Load balancing')
    expect(assignedByText({ rule: 'Hardware questions', deleted: true })).toBe('Rule: Hardware questions (deleted)')
    expect(assignedByText({ rule: '', deleted: true })).toBe('A rule that was deleted')
    expect(assignedByText(null)).toBe('')
    expect(assignedByText(undefined)).toBe('')
  })
  it('embed and preview paths', () => {
    expect(embedPath('/book/h/ana/intro')).toBe('/book/e/h/ana/intro')
    expect(previewPath('/book/h/ana/intro')).toBe('/book/h/ana/intro?preview=1')
  })
})

describe('templates', () => {
  it('has Sales demo (30 min) and at least three more, and each validates once titled', () => {
    const t = eventTemplates()
    expect(t.length).toBeGreaterThanOrEqual(4)
    const sales = t.find((x) => x.id === 'sales-demo')!
    expect(sales.label).toBe('Sales demo (30 min)')
    expect(sales.form.duration_minutes).toBe(30)
    expect(sales.form.name).toBe('')
    for (const x of t) expect(Object.keys(validate({ ...x.form, owner_kind: 'Host', team: '', kind: 'One-on-one' }))).toEqual([])
  })
})

describe('QuestionEditor', () => {
  it('adds, orders, flags required and edits choices', async () => {
    const form = reactive(blankForm())
    const w = mount(QuestionEditor, { attachTo: document.body, props: { form, errors: {} } })
    expect(w.find('[data-testid="fixed-name"]').exists()).toBe(true)
    expect(w.find('[data-testid="questions-empty"]').exists()).toBe(true)
    await w.find('[data-testid="add-question"]').trigger('click')
    await w.find('[data-testid="add-question"]').trigger('click')
    expect(form.questions.length).toBe(2)
    await w.find('[data-testid="q-label-0"]').setValue('Company')
    await w.find('[data-testid="q-label-1"]').setValue('Topic')
    expect(form.questions.map((q) => q.key)).toEqual(['company', 'topic'])
    await w.find('[data-testid="q-down-0"]').trigger('click')
    expect(form.questions.map((q) => q.label)).toEqual(['Topic', 'Company'])
    form.questions[0].type = 'radio'
    await tick()
    expect(w.find('[data-testid="q-options-0"]').exists()).toBe(true)
    await w.find('[data-testid="q-add-option-0"]').trigger('click')
    await w.find('[data-testid="q-option-0-0"]').setValue('A')
    await w.find('[data-testid="q-option-0-1"]').setValue('B')
    expect(form.questions[0].options).toBe('A\nB')
    await w.find('[data-testid="q-remove-1"]').trigger('click')
    expect(form.questions.length).toBe(1)
    w.unmount()
  })
})

describe('LocationTab', () => {
  it('disables Google Meet and Zoho Meeting with Connect first; Jitsi says no setup', async () => {
    const form = reactive(blankForm())
    const w = mount(LocationTab, { attachTo: document.body, props: { form, errors: {}, options: [{ type: 'Jitsi', selectable: true }, { type: 'Google Meet', selectable: false, reason: 'x' }] }, global: { stubs: { RouterLink: true } } })
    const radios = w.findAll('[role="radio"]')
    expect(radios.length).toBe(6)
    const byText = (t: string) => radios.find((r) => r.text().includes(t))!
    expect(byText('Jitsi').text()).toContain('No setup needed')
    for (const t of ['Google Meet', 'Zoho Meeting']) {
      const r = byText(t)
      expect(r.attributes('disabled')).toBeDefined()
      expect(r.text()).toContain('Connect first')
      expect(r.text()).toContain('on the Integrations page')
    }
    expect(byText('Custom link').attributes('disabled')).toBeUndefined()
    w.unmount()
  })
  it('enables Google Meet when the server says so', () => {
    const form = reactive(blankForm())
    const w = mount(LocationTab, { props: { form, errors: {}, options: [{ type: 'Google Meet', selectable: true }] }, global: { stubs: { RouterLink: true } } })
    expect(w.findAll('[role="radio"]').find((r) => r.text().includes('Google Meet'))!.attributes('disabled')).toBeUndefined()
    expect(w.findAll('[role="radio"]').find((r) => r.text().includes('Zoho Meeting'))!.attributes('disabled')).toBeDefined()
  })
})

describe('ColorSwatches', () => {
  it('uses radios and a hex field, no native colour input', async () => {
    const w = mount(ColorSwatches, { props: { modelValue: '#4361EE' } })
    expect(w.findAll('[role="radio"]').length).toBe(8)
    expect(w.find('input[type="color"]').exists()).toBe(false)
    await w.find('[data-testid="color-hex"]').setValue('e2751a')
    expect(w.emitted('update:modelValue')!.at(-1)).toEqual(['#E2751A'])
    await w.find('[data-testid="color-hex"]').setValue('zzz')
    expect(w.text()).toContain('Enter a colour like #4361EE.')
  })
})

describe('ShareTab', () => {
  it('shows the link and an embed snippet', () => {
    const form = reactive({ ...blankForm(), url: '/book/h/ana/intro', name: 'ET-1' })
    const w = mount(ShareTab, { props: { form } })
    expect((w.find('[data-testid="share-link"]').element as HTMLInputElement).value).toContain('/book/h/ana/intro')
    const code = (w.find('[data-testid="share-embed"]').element as HTMLTextAreaElement).value
    expect(code).toContain('data-benchpress-inline')
    expect(code).toContain('/book/e/h/ana/intro')
    expect(code).toContain('embed.js')
  })
})

describe('TeamTab (assignment rules 44-ux §5)', () => {
  const pickable = [
    { name: 'H1', display_name: 'Demo Host One' },
    { name: 'H2', display_name: 'Demo Host Two' },
    { name: 'H3', display_name: 'Demo Host Three' },
  ]
  const rr = () =>
    reactive({
      ...blankForm(),
      owner_kind: 'Team' as const,
      team: 'TM1',
      kind: 'Round robin' as Kind,
      hosts: [
        { host: 'H1', display_name: 'Demo Host One', role: 'Rotating' as const },
        { host: 'H2', display_name: 'Demo Host Two', role: 'Rotating' as const },
        { host: 'H3', display_name: 'Demo Host Three', role: 'Fixed' as const },
      ],
    })
  const mountTab = (form: ReturnType<typeof rr>, props: Record<string, unknown> = {}) =>
    mount(TeamTab, { attachTo: document.body, props: { form, errors: {}, pickable, ...props }, global: { stubs: { RouterLink: { template: '<a><slot /></a>' } } } })

  it('round robin: method radios, no priority or weight, order note and rule text follow the method', async () => {
    const form = rr()
    const w = mountTab(form, { ruleTexts: { 'Round Robin': 'Server words RR.', 'Load Balancing': 'Server words LB.' } })
    const group = w.find('[data-testid="f-assignment-method"]')
    expect(group.text()).toContain('How the host is picked')
    expect(w.find('[data-testid="method-round-robin"]').attributes('aria-checked')).toBe('true')
    expect(w.find('[data-testid="method-round-robin"]').attributes('role')).toBe('radio')
    expect(group.text()).toContain('Hosts take turns from the top. A busy host is skipped.')
    expect(group.text()).toContain('The free host with the fewest upcoming meetings gets it. Ties go to the higher host.')
    expect(w.find('[data-testid="host-priority-0"]').exists()).toBe(false)
    expect(w.find('[data-testid="host-weight-0"]').exists()).toBe(false)
    expect(w.text()).not.toMatch(/Priority|Weight/)
    expect(w.find('[data-testid="host-role-2"]').text()).toContain('Always included')
    expect(w.find('[data-testid="hosts-order-note"]').text()).toBe('Hosts marked Always included join every meeting.')
    expect(w.find('[data-testid="rule-text"]').text()).toBe('Server words RR.')
    await w.find('[data-testid="method-load-balancing"]').trigger('click')
    await tick()
    expect(form.assignment_method).toBe('Load Balancing')
    expect(w.find('[data-testid="hosts-order-note"]').text()).toBe('Hosts marked Always included join every meeting.')
    expect(w.find('[data-testid="rule-text"]').text()).toBe('Server words LB.')
    w.unmount()
  })
  it('falls back to the 53-design-review §2 words when the server sent none', async () => {
    const form = rr()
    const w = mountTab(form)
    expect(w.find('[data-testid="rule-text"]').text()).toBe('A host who is busy at the time the invitee picks is skipped, and the turn goes to the next free host.')
    form.assignment_method = 'Load Balancing'
    await tick()
    expect(w.find('[data-testid="rule-text"]').text()).toBe("Upcoming meetings are counted across all of a host's event types.")
    w.unmount()
  })
  it('the host order is the turn order: move up and down, ends aria-disabled, a polite status', async () => {
    const form = rr()
    const w = mountTab(form)
    expect(w.find('[data-testid="host-up-0"]').attributes('aria-disabled')).toBe('true')
    expect(w.find('[data-testid="host-down-2"]').attributes('aria-disabled')).toBe('true')
    expect(w.find('[data-testid="host-up-0"]').attributes('aria-label')).toBe('Move Demo Host One up')
    await w.find('[data-testid="host-down-0"]').trigger('click')
    await tick()
    expect(form.hosts.map((h) => h.host)).toEqual(['H2', 'H1', 'H3'])
    expect(w.find('[data-testid="hosts-status"]').text()).toBe('Demo Host One is now number 2 of 3.')
    await w.find('[data-testid="host-up-2"]').trigger('click')
    await tick()
    expect(form.hosts.map((h) => h.host)).toEqual(['H2', 'H3', 'H1'])
    await w.find('[data-testid="host-up-0"]').trigger('click') // the first row: nothing happens
    await tick()
    expect(form.hosts.map((h) => h.host)).toEqual(['H2', 'H3', 'H1'])
    expect(toPayload(form).hosts.map((h: { host: string }) => h.host)).toEqual(['H2', 'H3', 'H1'])
    await w.find('[data-testid="host-remove-1"]').trigger('click')
    await tick()
    expect(form.hosts.map((h) => h.host)).toEqual(['H2', 'H1'])
    w.unmount()
  })
  it('the rules line: a link to Settings for an admin, who sets them up for a host (no admin named)', async () => {
    const was = session.isAdmin
    try {
      session.isAdmin = false
      let w = mountTab(rr())
      let note = w.find('[data-testid="rules-note"]').text()
      expect(note).toContain("Assignment rules can send bookings to other hosts by the invitee's answer or the day.")
      expect(note).toContain('A Scheduler admin in your workspace sets them up.')
      expect(w.find('[data-testid="rules-link"]').exists()).toBe(false)
      w.unmount()
      session.isAdmin = true
      w = mountTab(rr())
      note = w.find('[data-testid="rules-note"]').text()
      expect(note).not.toContain('A Scheduler admin in your workspace')
      expect(w.find('[data-testid="rules-link"]').text()).toBe('Assignment rules')
      w.unmount()
    } finally {
      session.isAdmin = was
    }
  })
  it('collective: the list without method, order, roles or rule lines', () => {
    const form = rr()
    form.kind = 'Collective'
    const w = mountTab(form)
    expect(w.find('[data-testid="f-assignment-method"]').exists()).toBe(false)
    expect(w.find('[data-testid="host-up-0"]').exists()).toBe(false)
    expect(w.find('[data-testid="host-role-0"]').exists()).toBe(false)
    expect(w.find('[data-testid="host-remove-0"]').exists()).toBe(true)
    expect(w.find('[data-testid="hosts-order-note"]').exists()).toBe(false)
    expect(w.find('[data-testid="rule-text"]').exists()).toBe(false)
    expect(w.find('[data-testid="rules-note"]').exists()).toBe(false)
    w.unmount()
  })
  it('a method error from the server shows under the radio group', () => {
    const w = mountTab(rr(), { errors: { assignment_method: 'Choose how the host is picked.' } })
    expect(w.find('[data-testid="f-assignment-method-error"]').text()).toContain('Choose how the host is picked.')
    w.unmount()
  })
})
