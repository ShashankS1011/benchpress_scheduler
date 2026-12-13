// stores/setup.ts: host.get_setup_state, read once per dashboard load, keeps waitingOn and workspace only (plan 40
// §3.1, D-30: no admin is named to a host).
import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
vi.mock('@/api', () => ({ api: { get: (...a: any[]) => get(...a), post: vi.fn() }, ApiError: class extends Error {} }))
import * as store from './setup'
import { isWaitingOn, loadSetup, normaliseSetup, resetSetup, setup } from './setup'

// The sample answer of plan 40 §3.1, as written there.
const SAMPLE = {
  waiting_on: [{ key: 'calendar_keys', by: 'system_manager' }],
  workspace: {
    ready: false,
    steps: [
      { key: 'email', done: true, required: true, by: 'system_manager', can_do: false, detail: { account: 'Demo outbox' } },
      { key: 'integrations', done: false, required: false, by: 'system_manager', can_do: false, detail: { google: false } },
      { key: 'branding', done: false, required: true, by: 'scheduler_admin', can_do: true, detail: {} },
      { key: 'people', done: true, required: true, by: 'scheduler_admin', can_do: true, detail: { hosts: 4, invited: 0 } },
      { key: 'teams', done: true, required: false, by: 'scheduler_admin', can_do: true, detail: { teams: 1 } },
    ],
  },
}
const clone = <T>(v: T): T => JSON.parse(JSON.stringify(v))
const DATA_KEYS = ['waitingOn', 'workspace']

describe('setup store', () => {
  beforeEach(() => {
    resetSetup()
    get.mockReset()
  })

  it('reads the plan §3.1 sample answer', async () => {
    get.mockResolvedValue(clone(SAMPLE))
    await loadSetup({ fresh: true })
    expect(get).toHaveBeenCalledTimes(1)
    expect(get).toHaveBeenCalledWith('host.get_setup_state')
    expect(setup.loaded).toBe(true)
    expect(setup.error).toBeNull()
    expect(setup.waitingOn).toEqual([{ key: 'calendar_keys', by: 'system_manager' }])
    expect(isWaitingOn('calendar_keys')).toBe(true)
    expect(isWaitingOn('email')).toBe(false)
    expect(setup.workspace?.ready).toBe(false)
    expect(setup.workspace?.steps.map((s) => s.key)).toEqual(['email', 'integrations', 'branding', 'people', 'teams'])
    expect(setup.workspace?.steps[0]).toEqual({ key: 'email', done: true, required: true, by: 'system_manager', can_do: false, detail: { account: 'Demo outbox' } })
    expect(setup.workspace?.steps[3].detail).toEqual({ hosts: 4, invited: 0 })
  })

  it('a host gets workspace null', async () => {
    get.mockResolvedValue({ waiting_on: [{ key: 'email', by: 'system_manager' }, { key: 'mail_failed', by: 'scheduler_admin' }], workspace: null })
    await loadSetup()
    expect(setup.workspace).toBeNull()
    expect(setup.waitingOn.map((w) => w.key)).toEqual(['email', 'mail_failed'])
  })

  it('ignores an unexpected `admins` key (D-30): no name, address or count reaches the store', async () => {
    const answer = {
      ...clone(SAMPLE),
      admins: [{ full_name: 'Demo Admin', user: 'demo.admin@example.com' }],
      admin_count: 1,
    }
    answer.waiting_on[0] = { ...answer.waiting_on[0], admin: 'Demo Admin' } as any
    get.mockResolvedValue(answer)
    await loadSetup({ fresh: true })
    // the same result as the plain sample
    const plain = normaliseSetup(clone(SAMPLE))
    expect(setup.waitingOn).toEqual(plain.waitingOn)
    expect(setup.workspace).toEqual(plain.workspace)
    const kept = JSON.stringify({ waitingOn: setup.waitingOn, workspace: setup.workspace })
    expect(kept).not.toContain('Demo Admin')
    expect(kept).not.toContain('demo.admin@example.com')
    expect(kept).not.toContain('admin_count')
    expect(Object.keys(setup)).not.toContain('admins')
  })

  it('exposes waitingOn and workspace only, and no helper that returns a name', () => {
    const data = Object.keys(setup).filter((k) => !['loading', 'loaded', 'error'].includes(k))
    expect(data).toEqual(DATA_KEYS)
    expect(Object.keys(store).filter((k) => /admin|name|person|who/i.test(k))).toEqual([])
  })

  it('asks once per dashboard load: concurrent callers share the request, later callers reuse the answer', async () => {
    let release!: (v: unknown) => void
    get.mockReturnValue(new Promise((r) => (release = r)))
    const a = loadSetup({ fresh: true })
    const b = loadSetup()
    const c = loadSetup({ fresh: true })
    expect(setup.loading).toBe(true)
    release(clone(SAMPLE))
    await Promise.all([a, b, c])
    expect(get).toHaveBeenCalledTimes(1)
    await loadSetup()
    expect(get).toHaveBeenCalledTimes(1)
    get.mockResolvedValue(clone(SAMPLE))
    await loadSetup({ fresh: true })
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('keeps the last good answer when a request fails', async () => {
    get.mockResolvedValueOnce(clone(SAMPLE))
    await loadSetup({ fresh: true })
    const err = Object.assign(new Error('offline'), { status: 0 })
    get.mockRejectedValueOnce(err)
    await loadSetup({ fresh: true })
    expect(setup.error).toBe(err)
    expect(setup.loading).toBe(false)
    expect(setup.workspace?.steps).toHaveLength(5)
  })

  it('drops unknown keys and bad shapes', () => {
    const n = normaliseSetup({ waiting_on: [{ key: 'something_new', by: 'x' }, 'email', { key: 'email', by: 'nobody' }], workspace: { ready: 1, steps: [{ key: 'branding', done: 1, detail: { a: { nested: 1 }, b: 2 } }, { key: 'other' }] } })
    expect(n.waitingOn).toEqual([{ key: 'email', by: 'scheduler_admin' }])
    expect(n.workspace).toEqual({ ready: true, steps: [{ key: 'branding', done: true, required: false, by: 'scheduler_admin', can_do: false, detail: { b: 2 } }] })
    expect(normaliseSetup(null)).toEqual({ waitingOn: [], workspace: null })
  })

  it('an answer that lands after a reset is not written', async () => {
    let release!: (v: unknown) => void
    get.mockReturnValue(new Promise((r) => (release = r)))
    const p = loadSetup({ fresh: true })
    resetSetup()
    release(clone(SAMPLE))
    await p
    expect(setup.loaded).toBe(false)
    expect(setup.workspace).toBeNull()
  })
})
